"""The supervisor and the worker's heartbeat (docs/KOZ.md §14.1, §14.4), with a scripted fake
worker (tests/fake_worker.py) as real child processes: restarts and their backoff, a hang, a stop
and a restart asked by the worker, why the last run ended (``runs.jsonl``, the ``running`` mark
and the PC's boot), pauses, and one box per data folder."""

from __future__ import annotations

import itertools
import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from koz_agent import cli
from koz_agent.heartbeat import Heart, WorkerLink, clean_detail, crash_detail
from koz_agent.instance import InstanceLock, mutex_name, running
from koz_agent.supervisor import (
    Mark,
    PauseClock,
    RunLog,
    Supervisor,
    exit_detail,
    why_left,
    worker_std,
)

FAKE = Path(__file__).with_name("fake_worker.py")


def _supervisor(tmp_path: Path, modes: str, **kwargs) -> tuple[Supervisor, Path]:
    notes = tmp_path / "fake.jsonl"
    env = dict(os.environ, KOZ_FAKE=modes, KOZ_FAKE_LOG=str(notes))
    options = {
        "keep_awake": False,
        "handle_signals": False,
        "delays": (0.0, 1.0, 2.0),
        "quick_s": 30.0,
        "hang_s": 1.0,
        "turn_s": 0.05,
        "stop_wait_s": 5.0,
        **kwargs,
    }
    return Supervisor([sys.executable, str(FAKE)], tmp_path / "home", env=env, **options), notes


def _notes(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _until(check, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.05)


def _in_thread(supervisor: Supervisor) -> tuple[threading.Thread, list]:
    result: list = []
    thread = threading.Thread(target=lambda: result.append(supervisor.run()), daemon=True)
    thread.start()
    return thread, result


def _ends(supervisor: Supervisor) -> list[dict]:
    return [r for r in supervisor.runs.records() if r.get("event") == "end"]


def test_a_worker_that_keeps_failing_is_started_again_later_and_later(tmp_path):
    supervisor, notes = _supervisor(tmp_path, "crash,crash,die,beat")
    thread, result = _in_thread(supervisor)
    _until(lambda: any(n.get("worker") == 4 and n.get("started") for n in _notes(notes)))
    time.sleep(0.3)
    supervisor.request_stop("closed")
    thread.join(15)
    assert result == [0] and not supervisor.mark.path.exists()
    starts = [n["t"] for n in _notes(notes) if n.get("started")]
    gaps = [b - a for a, b in itertools.pairwise(starts)]
    assert len(starts) == 4  # at once, then 1 s, then 2 s (whatever a process takes to start)
    assert gaps[1] - gaps[0] >= 0.6 and gaps[2] - gaps[1] >= 0.6 and gaps[2] >= 2.0
    ends = _ends(supervisor)
    assert [e["why"] for e in ends] == ["crash", "crash", "crash", "closed"]
    assert ends[0]["detail"] == "MemoryError: in … at 0x…"  # no path, no address
    assert ends[2]["detail"] == "exit code 3"
    last = next(n for n in _notes(notes) if n.get("worker") == 4 and n.get("started"))
    assert last["info"]["restarts"] == 3 and last["info"]["last_exit"]["detail"] == "exit code 3"
    assert any(n.get("heard", {}).get("stop") == "closed" for n in _notes(notes))
    records = supervisor.runs.records()
    assert records[0]["event"] == "up" and records[-1] == {**records[-1], "event": "down"}


def test_a_worker_that_stops_beating_is_killed_and_started_again(tmp_path):
    supervisor, notes = _supervisor(tmp_path, "hang,beat")
    thread, _result = _in_thread(supervisor)
    _until(lambda: any(n.get("worker") == 2 and n.get("started") for n in _notes(notes)))
    supervisor.request_stop("stopped")
    thread.join(15)
    hang, stopped = _ends(supervisor)
    assert (hang["why"], hang["detail"]) == ("hang", "control")
    assert stopped["why"] == "stopped"
    second = next(n for n in _notes(notes) if n.get("worker") == 2 and n.get("started"))
    assert second["info"]["last_exit"]["why"] == "hang"
    assert second["info"]["last_exit"]["detail"] == "control"


def test_a_worker_that_stops_stops_everything(tmp_path):
    supervisor, _notes_path = _supervisor(tmp_path, "stop")
    assert supervisor.run() == 0
    [end] = _ends(supervisor)
    assert end["why"] == "stopped" and end["code"] == 0
    assert supervisor.runs.records()[-1]["event"] == "down"
    assert not supervisor.mark.path.exists()


def test_a_restart_starts_the_worker_again_at_once(tmp_path):
    supervisor, notes = _supervisor(tmp_path, "restart,stop")
    assert supervisor.run() == 0
    first, second = (n for n in _notes(notes) if n.get("started"))
    assert second["t"] - first["t"] < 2.5  # no backoff (a slow PC takes a while to start one)
    assert second["info"]["restarts"] == 1 and second["info"]["last_exit"] is None
    restart, _stop = _ends(supervisor)
    assert (restart["why"], restart["detail"], restart["code"]) == ("stopped", "restart", 75)


class _BootClock:
    def __init__(self) -> None:
        self.offset = 0.0

    def __call__(self) -> float:
        return time.monotonic() + self.offset


def test_a_pause_of_the_pc_is_told_to_the_worker_until_it_sent_it(tmp_path):
    boot = _BootClock()
    supervisor, notes = _supervisor(tmp_path, "beat", clock=boot)
    thread, _result = _in_thread(supervisor)
    _until(lambda: any(n.get("started") for n in _notes(notes)))
    boot.offset += 45.0  # the PC slept 45 s (the boot clock runs on during sleep)
    _until(lambda: any("pause" in n.get("heard", {}) for n in _notes(notes)))
    _until(lambda: supervisor.pending == [])  # the worker said it sent it
    supervisor.request_stop("stopped")
    thread.join(15)
    pauses = [r for r in supervisor.runs.records() if r.get("event") == "pause"]
    assert len(pauses) == 1 and pauses[0]["from"] <= pauses[0]["to"]


def test_the_pause_clock_counts_on_the_boot_clock():
    boot, wall = [100.0], [1_796_979_600.0]  # 2026-12-11T09:00:00Z
    clock = PauseClock(lambda: boot[0], lambda: wall[0], gap_s=30.0)
    assert clock.turn() is None
    boot[0] += 1.0
    wall[0] += 3600.0  # the wall clock jumped (a time sync): not a pause
    assert clock.turn() is None
    boot[0] += 570.0
    wall[0] += 570.0  # 9.5 minutes asleep
    pause = clock.turn()
    assert pause == {"from": "2026-12-11T10:00:00Z", "to": "2026-12-11T10:09:30Z"}
    boot[0] += 29.0
    assert clock.turn() is None


def test_why_the_last_run_ended_without_a_word():
    assert why_left({"boot": 1000.0}, 1004.0, None) == "unknown"  # the same boot: killed
    assert why_left({"boot": 1000.0}, 9000.0, None) == "restarted"  # the PC started again
    assert why_left({"boot": 1000.0, "boot_id": "a"}, 1000.0, "b") == "restarted"
    assert why_left({"boot_id": "a"}, 5.0, "a") == "unknown"
    assert why_left({}, 5.0, None) == "unknown"  # a mark that can't be read


@pytest.mark.parametrize(
    ("boot", "why"), [((5_000.0, None), "restarted"), ((1_000.5, None), "unknown")]
)
def test_a_mark_left_behind_becomes_the_last_exit(tmp_path, boot, why):
    home = tmp_path / "home"
    Mark(home / "running.json").write({"pid": 4, "boot": 1_000.0, "alive": "2026-12-11T08:46:13Z"})
    supervisor, notes = _supervisor(tmp_path, "stop", boot=lambda: boot)
    assert supervisor.run() == 0
    found = supervisor.runs.records()[0]
    assert found["event"] == "end" and found["why"] == why and found["at"] == "2026-12-11T08:46:13Z"
    first = next(n for n in _notes(notes) if n.get("started"))
    assert first["info"]["last_exit"] == {"at": "2026-12-11T08:46:13Z", "why": why, "detail": None}
    again, notes_again = _supervisor(tmp_path / "again", "stop")
    again.runs = supervisor.runs  # the same runs.jsonl, no mark: its last end was a stop
    again.mark = Mark(home / "running.json")
    assert again.run() == 0
    assert next(n for n in _notes(notes_again) if n.get("started"))["info"]["last_exit"] is None


def test_runs_jsonl_keeps_its_last_200_lines(tmp_path):
    runs = RunLog(tmp_path / "runs.jsonl")
    for i in range(260):
        runs.append({"event": "start", "worker": i})
    records = runs.records()
    assert 200 <= len(records) <= 220 and records[-1]["worker"] == 259
    assert runs.last("start")["worker"] == 259 and runs.last("end") is None


def test_one_box_per_data_folder(tmp_path, monkeypatch, capsys):
    first = InstanceLock(tmp_path)
    assert first.acquire() and running(tmp_path)
    assert InstanceLock(tmp_path).acquire() is False
    monkeypatch.setenv("KOZ_HOME", str(tmp_path))
    assert cli.main(["run", "--scene", "demo", "--offline", "--port", "18799"]) == 0
    assert "Ko‘z is already running" in capsys.readouterr().out
    first.release()
    assert not running(tmp_path)
    assert mutex_name(tmp_path).startswith("Local\\DaybookKozBox-")


def test_exit_codes_in_words():
    assert exit_detail(-9) == "killed by SIGKILL"
    assert exit_detail(3221225477) == "exit code 0xC0000005"
    assert exit_detail(2) == "exit code 2"


def test_an_error_is_told_without_paths_addresses_or_secrets():
    said = (
        'Traceback (most recent call last):\n  File "/home/kassa/box.py", line 3\n'
        "OSError: [Errno 28] No space left: '/home/kassa/.local/share/daybook-koz/x.sqlite3' "
        "rtsp://admin:hunter2@192.168.0.250 at 0x7f8b2a7fe640"
    )
    detail = clean_detail(said)
    assert detail.startswith("OSError: [Errno 28] No space left: '…'")
    assert "hunter2" not in detail and "0x…" in detail and "/home" not in detail
    assert crash_detail(MemoryError()) == "MemoryError"
    assert crash_detail(ValueError(r"bad C:\Users\Kassa\AppData\x")) == "ValueError: bad …"


class _Link:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    def send(self, **message) -> bool:
        self.sent.append(message)
        return True


def test_the_heart_beats_only_while_every_loop_turns(caplog):
    link = _Link()
    turns = {"bulk": time.monotonic()}
    heart = Heart(link, interval=0.05, stuck_s=0.5)
    heart.watch(lambda: {"control": time.monotonic(), **turns})  # control always turns
    heart.start()
    try:
        _until(lambda: heart.beats >= 3, 5)
        with caplog.at_level(logging.ERROR):
            turns["bulk"] = time.monotonic() - 10  # the bulk lane stopped turning
            _until(lambda: {"stuck": "bulk"} in link.sent, 5)
            beats = heart.beats
            time.sleep(0.3)
            assert heart.beats == beats  # no beat while it is stuck
        assert "the bulk loop has not turned" in caplog.text and "koz-heart" in caplog.text
        turns["bulk"] = time.monotonic() + 3600  # it turns again: the beats come back
        _until(lambda: heart.beats > beats, 5)
    finally:
        heart.stop()


def test_closing_the_worker_link_never_waits_for_its_listening_thread():
    """On Windows, closing the pipe that the listening thread is reading waited for that read,
    so a worker that asked for a restart hung until the supervisor gave it up as stuck."""
    beat_r, beat_w = os.pipe()
    ctl_r, ctl_w = os.pipe()
    link = WorkerLink({"pipe": [beat_w, ctl_r]})
    heard = []
    link.listen(heard.append)  # blocked reading the supervisor's pipe
    closed = threading.Event()
    threading.Thread(target=lambda: (link.close(), closed.set()), daemon=True).start()
    try:
        assert closed.wait(5.0), "closing the link waited for the listening thread"
    finally:
        os.close(ctl_w)  # the listener hears the end and stops
        os.close(beat_r)


def test_a_supervisor_without_a_console_gives_its_worker_nowhere_to_print(monkeypatch):
    """koz-box.exe has no console: its worker got a pipe nobody reads and crashed at its first
    print, again and again."""
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    assert worker_std() == {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}


def test_a_supervisor_with_a_console_or_a_file_shares_it(monkeypatch, tmp_path):
    with open(tmp_path / "out.txt", "w") as out:
        monkeypatch.setattr(sys, "stdout", out)
        monkeypatch.setattr(sys, "stderr", out)
        assert worker_std() == {}


def test_printing_without_a_console_never_stops_the_box(monkeypatch):
    class Refuses:
        def write(self, _text):
            raise OSError(22, "Invalid argument")

        def flush(self):
            raise OSError(22, "Invalid argument")

    monkeypatch.setattr(sys, "stdout", Refuses())
    cli._print("Ko‘z agent 0.4.0 · scene demo")
    cli._print("\r  downloading the model… 40%", end="")
