"""The status page's local API and the commands that use it (docs/KOZ.md §14.1, §14.6): only
with ``local.key`` and never from a browser; ``koz-agent status`` (also while stopped), ``stop``
and ``restart`` against a real supervised box."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

from koz_agent import cli, control
from koz_agent.agent import Agent
from koz_agent.clock import FakeClock
from koz_agent.detectors import SimDetector
from koz_agent.sources import make_sim_sources
from koz_agent.status import StatusServer
from koz_agent.supervisor import RunLog

from .conftest import T0


@pytest.fixture
def api(tmp_path):
    clock = FakeClock(T0)
    agent = Agent(
        clock=clock,
        sources=make_sim_sources("demo", 1, clock, threaded=False, start=T0),
        detector_for=lambda _s: SimDetector(),
    )
    asked: list[str] = []
    key = control.local_key(tmp_path, create=True)
    server = StatusServer(agent, port=0, local_key=key, on_control=asked.append)
    port = server.start()
    yield port, key, asked
    server.stop()


def _post(port, path, headers=None, method="POST"):
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=b"" if method == "POST" else None, method=method
    )
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def test_only_the_local_key_stops_or_restarts_the_box(api):
    port, key, asked = api
    assert _post(port, "/api/stop") == 403  # no key
    assert _post(port, "/api/stop", {"X-Koz-Local": "guess"}) == 403
    # a web page: even with the key (it can't have it) a request with an Origin is refused
    assert _post(port, "/api/stop", {"X-Koz-Local": key, "Origin": "http://127.0.0.1:5173"}) == 403
    assert _post(port, "/api/stop", {"X-Koz-Local": key, "Host": "evil.example"}) == 403
    assert _post(port, "/api/stop", method="OPTIONS") == 403  # no preflight for the header
    assert _post(port, "/api/pause", {"X-Koz-Local": key}) == 404
    assert asked == []
    assert _post(port, "/api/restart", {"X-Koz-Local": key}) == 202
    assert _post(port, "/api/stop", {"X-Koz-Local": key}) == 202
    deadline = time.monotonic() + 5
    while len(asked) < 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert sorted(asked) == ["restart", "stop"]


def test_the_local_key_is_written_once_for_this_user_only(tmp_path):
    key = control.local_key(tmp_path, create=True)
    assert key and len(key) >= 40 and control.local_key(tmp_path) == key
    assert control.local_key(tmp_path, create=True) == key
    if sys.platform != "win32":
        assert os.stat(tmp_path / "local.key").st_mode & 0o777 == 0o600
    assert control.local_key(tmp_path / "other") is None


def test_status_says_the_last_stop_while_the_box_is_stopped(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("KOZ_HOME", str(tmp_path))
    runs = RunLog(tmp_path / "runs.jsonl")
    runs.append({"at": "2026-12-11T08:46:13Z", "event": "end", "why": "crash", "detail": "OSError"})
    assert cli.main(["status"]) == 3
    out = capsys.readouterr().out
    assert "Ko‘z is not running" in out and "crashed" in out and "OSError" in out
    assert cli.main(["status", "--json"]) == 3
    found = json.loads(capsys.readouterr().out)
    assert found["running"] is False and found["last_stop"]["why"] == "crash"
    assert cli.main(["stop"]) == 0 and "not running" in capsys.readouterr().out


def test_restart_replaces_an_older_boxs_task_and_starts_a_box_set_up(monkeypatch, capsys):
    """A silent update runs ``koz-agent restart``: the task gets this box's form, and a box set
    up but not running is started in the background."""
    from koz_agent.settings import NvrSettings, Settings

    refreshed, restarted = [], []
    monkeypatch.setattr(cli, "_refresh_task", lambda: refreshed.append(True))
    monkeypatch.setattr(
        control, "restart_box", lambda root, port: restarted.append(port) or "started"
    )
    assert cli.main(["restart"]) == 2 and refreshed == []  # not set up: nothing to start
    settings = Settings(nvrs=[NvrSettings("192.168.1.64", channels=[{"id": 1, "name": "K"}])])
    settings.save(cli._paths()["settings"])
    assert cli.main(["restart"]) == 0 and refreshed == [True] and restarted == [8737]
    assert "Ko‘z started in the background" in capsys.readouterr().out


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_status_restart_and_stop_a_real_supervised_box(tmp_path):
    """The real thing: ``run`` (the supervisor) and its worker as child processes."""
    port = _free_port()
    (tmp_path / "agent.json").write_text(json.dumps({"status_port": port}))
    env = dict(os.environ, KOZ_HOME=str(tmp_path))
    out = open(tmp_path / "box.out", "w")  # noqa: SIM115
    command = [sys.executable, "-m", "koz_agent", "run", "--scene", "demo", "--offline"]
    box = subprocess.Popen(
        [*command, "--no-record", "--no-video"], env=env, stdout=out, stderr=subprocess.STDOUT
    )
    try:
        assert control.wait(lambda: control.page(port) is not None, 60), "the box did not start"
        found = control.state(tmp_path, port)
        assert found["running"] and found["answers"] and found["restarts"] == 0
        assert control.restart_box(tmp_path, port) == "restarted"
        assert control.state(tmp_path, port)["restarts"] == 1
        assert control.stop_box(tmp_path, port) == "stopped"
        assert box.wait(timeout=30) == 0
    finally:
        if box.poll() is None:
            box.kill()
        out.close()
    records = RunLog(tmp_path / "runs.jsonl").records()
    ends = [(r["why"], r.get("detail")) for r in records if r["event"] == "end"]
    assert ends == [("stopped", "restart"), ("stopped", None)], (tmp_path / "box.out").read_text()
    assert records[-1]["event"] == "down" and not (tmp_path / "running.json").exists()
