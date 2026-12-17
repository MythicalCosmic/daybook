"""The supervisor of the Ko‘z box (docs/KOZ.md §14.1, §14.4): what ``koz-agent run`` is.

``run`` starts the real work, ``koz-agent worker``, as a child process and starts it again when
it ends for any reason but a stop: at once, then after 2, 5, 10, 30 and 60 s while it keeps
failing within a minute of starting. The worker beats every second over a pipe while each of its
loops turned in the last 60 s (``heartbeat.Heart``); a worker without a beat for 90 s is killed and
started again (``hang``). The worker's exit codes: 0, stop (the supervisor ends too); 75, restart
(the supervisor starts it again at once).

Every start and end of the worker goes to ``runs.jsonl`` in the data folder (the last 200 lines),
with why it ended (``WHYS``). While it runs the supervisor keeps a ``running`` mark
(``running.json``) with the PC's boot, refreshed every 15 s: found at the next start, it means
the supervisor had no chance to say why it stopped, and the boot tells which: another boot is
``restarted`` (a power cut, a reset, an update), the same boot ``unknown`` (killed from outside).
The supervisor's 1-second clock (``PauseClock``): a gap over 30 s means the PC slept or froze, a
pause ``{"from", "to"}`` the worker reports to Daybook (``health``, §14.5).

The worker learns what it reports from the environment (``KOZ_SUPERVISOR``: when the supervisor
started, the restarts, the last stop, the pauses not sent yet, whether it runs in the background
and keeps the PC awake) and, while it runs, from the second pipe: ``{"pause": …}``,
``{"awake": …}`` and ``{"stop": why}``. It answers ``{"beat": 1}``, ``{"stuck": loop}``,
``{"crash": "the error's last line"}`` and ``{"sent": [pause "from" …]}``.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .clock import iso
from .heartbeat import clean_detail
from .power import (
    KeepAwake,
    boot_clock,
    boot_info,
    has_console,
    on_console_event,
    system_stopping,
    watch_session_end,
)

log = logging.getLogger(__name__)

EXIT_STOP, EXIT_RESTART = 0, 75
DELAYS_S = (0.0, 2.0, 5.0, 10.0, 30.0, 60.0)  # restarts while it keeps failing within…
QUICK_S = 60.0  # …a minute of starting
HANG_S = 90.0  # no beat this long: killed (``hang``)
PAUSE_S = 30.0  # a gap of the 1-second clock over this: the PC slept or froze
MARK_EVERY_S = 15.0
AWAKE_EVERY_S = 60.0
STOP_WAIT_S = 25.0  # a worker asked to stop has this long before it is killed…
QUICK_STOP_S = 3.0  # …or this, when Windows ends the supervisor within seconds anyway
RUNS_KEEP = 200
PAUSES_KEEP = 10
BOOT_SLACK_S = 30.0  # boot times computed from the clock agree within this on one boot
WHYS = ("crash", "hang", "closed", "shutdown", "restarted", "stopped", "unknown")
ENV = "KOZ_SUPERVISOR"


class RunLog:
    """``runs.jsonl``: one JSON object a line, the last ``keep`` lines kept."""

    def __init__(self, path: Path, keep: int = RUNS_KEEP) -> None:
        self.path = Path(path)
        self.keep = keep
        self._lock = threading.Lock()
        self._count: int | None = None

    def append(self, record: dict) -> None:
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
                self._count = len(self._lines()) if self._count is None else self._count + 1
                if self._count > self.keep + 20:  # trimmed now and then, not on every line
                    lines = self._lines()[-self.keep :]
                    tmp = self.path.with_suffix(".tmp")
                    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
                    os.replace(tmp, self.path)
                    self._count = len(lines)
            except OSError as exc:
                log.warning("cannot write %s: %s", self.path.name, exc)

    def _lines(self) -> list[str]:
        try:
            text = self.path.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return []
        return [line for line in text.splitlines() if line.strip()]

    def records(self) -> list[dict]:
        found = []
        for line in self._lines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                found.append(record)
        return found

    def last(self, event: str) -> dict | None:
        return next((r for r in reversed(self.records()) if r.get("event") == event), None)


class Mark:
    """``running.json``: the supervisor runs (its pid, since when, the PC's boot)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def read(self) -> dict | None:
        """The mark, None when there is none; ``{}`` for one that can't be read (still a mark)."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def write(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:  # someone reads it right now (koz-agent status): next time
            log.debug("cannot write %s: %s", self.path.name, exc)

    def remove(self) -> None:
        with contextlib.suppress(OSError):
            self.path.unlink()


def why_left(mark: dict, boot: float, boot_id: str | None) -> str:
    """Why the last run ended without a word, from the mark it left: ``restarted`` when the PC
    started again since (another boot), else ``unknown``."""
    left_id = mark.get("boot_id")
    if left_id and boot_id:
        return "restarted" if left_id != boot_id else "unknown"
    left = mark.get("boot")
    if isinstance(left, int | float) and abs(boot - float(left)) > BOOT_SLACK_S:
        return "restarted"
    return "unknown"


def last_exit(record: dict | None) -> dict | None:
    """``health``'s ``last_exit`` (§14.5) from an ``end`` record: null for a stop."""
    if not record or record.get("why") in (None, "stopped"):
        return None
    return {"at": record.get("at"), "why": record.get("why"), "detail": record.get("detail")}


class PauseClock:
    """The supervisor's 1-second clock: a turn more than ``gap_s`` after the last one is a pause
    of the PC (asleep or frozen), told as wall-clock times. It counts on the boot clock, which
    runs on during sleep and never jumps with the wall clock."""

    def __init__(
        self,
        boot: Callable[[], float] = boot_clock,
        wall: Callable[[], float] = time.time,
        gap_s: float = PAUSE_S,
    ) -> None:
        self.boot, self.wall, self.gap_s = boot, wall, gap_s
        self._boot: float | None = None
        self._wall = 0.0

    def turn(self) -> dict | None:
        boot, wall = self.boot(), self.wall()
        pause = None
        if self._boot is not None and boot - self._boot > self.gap_s:
            pause = {"from": iso(self._wall), "to": iso(wall)}
        self._boot, self._wall = boot, wall
        return pause


POSIX_SIGNALS = {1: "SIGHUP", 2: "SIGINT", 6: "SIGABRT", 9: "SIGKILL", 11: "SIGSEGV", 15: "SIGTERM"}


def exit_detail(code: int | None) -> str:
    if code is None:
        return "no exit code"
    if code < 0:
        try:
            name = signal.Signals(-code).name
        except ValueError:  # Windows' signal module has no SIGKILL, SIGHUP…
            name = POSIX_SIGNALS.get(-code)
        return f"killed by {name}" if name else f"killed by signal {-code}"
    if code > 0xFFFF:  # a Windows NTSTATUS such as 0xC0000005 (access violation)
        return f"exit code 0x{code & 0xFFFFFFFF:08X}"
    return f"exit code {code}"


def worker_std() -> dict:
    """Where the worker's stdout and stderr go: the supervisor's own (its console, or the file it
    writes to), else nowhere. A windowless koz-box.exe has none, and Popen then gave the worker a
    pipe that nobody reads: its first print failed (EINVAL) and it crashed again and again."""
    targets: dict = {}
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        try:
            usable = stream is not None and stream.fileno() >= 0
        except (OSError, ValueError, AttributeError):  # io.UnsupportedOperation is an OSError
            usable = False
        if not usable:
            targets[name] = subprocess.DEVNULL
    return targets


def worker_command(args: list[str]) -> list[str]:
    """``koz-agent worker`` with ``run``'s own options: the same program (``koz-box.exe`` starts
    ``koz-box.exe``, without a window), or this Python with the agent's module."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "worker", *args]
    return [sys.executable, "-m", "koz_agent", "worker", *args]


@dataclass
class _Worker:
    proc: subprocess.Popen
    number: int
    started: float  # time.monotonic()
    started_at: str
    ctl: object  # the pipe the supervisor writes to
    last_beat: float
    stuck: str | None = None
    crash: str | None = None


class Supervisor:
    def __init__(
        self,
        command: list[str],
        root: Path,
        *,
        keep_awake: bool = True,
        background: bool = False,
        popen: Callable[..., subprocess.Popen] = subprocess.Popen,
        env: dict | None = None,
        delays: tuple[float, ...] = DELAYS_S,
        quick_s: float = QUICK_S,
        hang_s: float = HANG_S,
        pause_s: float = PAUSE_S,
        turn_s: float = 1.0,
        stop_wait_s: float = STOP_WAIT_S,
        handle_signals: bool = True,
        boot: Callable[[], tuple[float, str | None]] = boot_info,
        clock: Callable[[], float] = boot_clock,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self.command = list(command)
        self.root = Path(root)
        self.background = background
        self.popen = popen
        self.env = env
        self.delays = delays
        self.quick_s = quick_s
        self.hang_s = hang_s
        self.turn_s = turn_s
        self.stop_wait_s = stop_wait_s
        self.handle_signals = handle_signals
        self.boot = boot
        self.wall = wall
        self.runs = RunLog(self.root / "runs.jsonl")
        self.mark = Mark(self.root / "running.json")
        self.awake = KeepAwake(keep_awake)
        self.pauses = PauseClock(clock, wall, pause_s)
        self.pending: list[dict] = []  # pauses the worker hasn't sent to Daybook yet
        self.last_exit: dict | None = None
        self.started_at = wall()
        self.started = 0  # workers started
        self.worker: _Worker | None = None
        self.exit_code = 0
        self._why: str | None = None  # why the supervisor itself stops
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._done = threading.Event()
        self._start_at = 0.0
        self._quick = 0
        self._mark_at = -1e9
        self._awake_at = time.monotonic()

    # --- from outside (signals, the console, Windows ending the session) ----------------------

    def request_stop(self, why: str) -> None:
        if self._why is None:
            self._why = why if why in WHYS else "stopped"
        self._wake.set()

    def wait_done(self, timeout: float) -> bool:
        return self._done.wait(timeout)

    # --- the loop ------------------------------------------------------------------------------

    def run(self) -> int:
        self._begin()
        try:
            while True:
                pause = self.pauses.turn()
                if pause is not None:
                    self._paused(pause)
                if self._why is not None:
                    self._stop_worker(self._why)
                    break
                now = time.monotonic()
                worker = self.worker
                if worker is None:
                    if now >= self._start_at:
                        self._start_worker()
                else:
                    code = worker.proc.poll()
                    if code is not None:
                        if self._ended(worker, code):
                            break
                        if self._start_at <= time.monotonic():
                            continue  # at once
                    elif now - worker.last_beat > self.hang_s:
                        self._hang(worker)
                        continue
                self._refresh(now)
                self._wake.wait(self.turn_s)
                self._wake.clear()
        finally:
            self._end()
        return self.exit_code

    def _begin(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        boot, boot_id = self.boot()
        left = self.mark.read()
        now = iso(self.wall())
        if left is not None:  # the last supervisor could not say why it stopped
            why = why_left(left, boot, boot_id)
            at = left.get("alive") or left.get("since") or now
            self.runs.append({"at": at, "event": "end", "why": why, "detail": None, "found": now})
            self.last_exit = {"at": at, "why": why, "detail": None}
            log.warning("the box's last run ended without a word at %s (%s)", at, why)
        else:
            self.last_exit = last_exit(self.runs.last("end"))
        self.awake.hold()
        self.runs.append(
            {
                "at": now,
                "event": "up",
                "pid": os.getpid(),
                "version": __version__,
                "background": self.background,
                "awake": self.awake.held,
            }
        )
        self._write_mark()
        self._handlers()
        log.info(
            "Ko‘z %s: the supervisor runs (pid %d, %s, keep awake %s)",
            __version__,
            os.getpid(),
            "in the background" if self.background else "in a console",
            "on" if self.awake.held else "off",
        )

    def _handlers(self) -> None:
        if not self.handle_signals or threading.current_thread() is not threading.main_thread():
            return
        if sys.platform == "win32":
            on_console_event(self.request_stop, self.wait_done)
            watch_session_end(self.request_stop, self.wait_done)
            return

        def closed(_signum, _frame) -> None:
            self.request_stop("closed")

        def terminated(_signum, _frame) -> None:
            self.request_stop("shutdown" if system_stopping() else "stopped")

        signal.signal(signal.SIGINT, closed)
        signal.signal(signal.SIGHUP, closed)
        signal.signal(signal.SIGTERM, terminated)

    def _end(self) -> None:
        if self.worker is not None:  # the loop failed: never leave a worker behind
            with contextlib.suppress(Exception):
                self._stop_worker(self._why or "stopped")
        self.runs.append({"at": iso(self.wall()), "event": "down", "why": self._why or "stopped"})
        self.mark.remove()
        self.awake.release()
        self._done.set()
        log.info("the supervisor stops (%s)", self._why or "stopped")

    def _refresh(self, now: float) -> None:
        if now - self._mark_at >= MARK_EVERY_S:
            self._write_mark()
        if now - self._awake_at >= AWAKE_EVERY_S:
            self._awake_at = now
            was = self.awake.held
            if self.awake.hold() != was and self.worker is not None:
                self._send(self.worker, awake=self.awake.held)

    def _write_mark(self) -> None:
        self._mark_at = time.monotonic()
        boot, boot_id = self.boot()
        worker = self.worker
        self.mark.write(
            {
                "pid": os.getpid(),
                "since": iso(self.started_at),
                "alive": iso(self.wall()),
                "boot": boot,
                "boot_id": boot_id,
                "worker_pid": worker.proc.pid if worker is not None else None,
                "version": __version__,
                "background": self.background,
            }
        )

    # --- the worker ----------------------------------------------------------------------------

    def _start_worker(self) -> None:
        self.started += 1
        number = self.started
        beat_r, beat_w = os.pipe()
        ctl_r, ctl_w = os.pipe()
        with self._lock:
            paused = list(self.pending)
        info = {
            "started": self.started_at,
            "restarts": number - 1,
            "last_exit": self.last_exit,
            "paused": paused,
            "background": self.background,
            "awake": self.awake.held,
            "worker": number,
        }
        # stdin from nowhere; stdout and stderr the supervisor's (its console, a file, or none).
        # On Windows naming one std handle makes Popen pass all three with the pipes below.
        kwargs: dict = {"stdin": subprocess.DEVNULL, **worker_std()}
        try:
            if sys.platform == "win32":
                import msvcrt

                handles = [msvcrt.get_osfhandle(beat_w), msvcrt.get_osfhandle(ctl_r)]
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                info.update(pipe=handles, handles=True)
                startup = subprocess.STARTUPINFO()  # type: ignore[attr-defined]
                startup.lpAttributeList = {"handle_list": handles}
                flags = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
                if not has_console():  # a console program started without one: no window
                    flags |= subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
                kwargs.update(startupinfo=startup, close_fds=True, creationflags=flags)
            else:
                info["pipe"] = [beat_w, ctl_r]
                kwargs["pass_fds"] = (beat_w, ctl_r)
            env = dict(self.env if self.env is not None else os.environ)
            env[ENV] = json.dumps(info)
            proc = self.popen(self.command, env=env, **kwargs)
        except OSError as exc:
            for fd in (beat_r, ctl_w):
                with contextlib.suppress(OSError):
                    os.close(fd)
            self.runs.append(
                {"at": iso(self.wall()), "event": "end", "worker": number, "why": "crash",
                 "detail": f"cannot start the worker: {exc.strerror or exc}"[:200]}
            )  # fmt: skip
            self._restart_later(0.0, "crash", "cannot start the worker")
            return
        finally:
            for fd in (beat_w, ctl_r):
                with contextlib.suppress(OSError):
                    os.close(fd)
        now = time.monotonic()
        worker = _Worker(
            proc, number, now, iso(self.wall()), os.fdopen(ctl_w, "wb", buffering=0), now
        )
        self.worker = worker
        threading.Thread(
            target=self._listen, args=(worker, beat_r), name=f"koz-beats-{number}", daemon=True
        ).start()
        self.runs.append(
            {"at": worker.started_at, "event": "start", "worker": number, "pid": proc.pid}
        )
        log.info("worker %d started (pid %d)", number, proc.pid)
        self._write_mark()

    def _listen(self, worker: _Worker, fd: int) -> None:
        buffer = b""
        try:
            with os.fdopen(fd, "rb", buffering=0) as pipe:
                while True:
                    chunk = pipe.read(4096)
                    if not chunk:
                        return  # the worker ended (or closed its end)
                    buffer += chunk
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        self._message(worker, line)
        except (OSError, ValueError):
            return

    def _message(self, worker: _Worker, line: bytes) -> None:
        try:
            message = json.loads(line)
        except ValueError:
            return
        if not isinstance(message, dict):
            return
        if "beat" in message:
            worker.last_beat = time.monotonic()
            worker.stuck = None
        if message.get("stuck"):
            worker.stuck = str(message["stuck"])[:60]
            log.error("worker %d: the %s loop stopped turning", worker.number, worker.stuck)
        if message.get("crash"):
            worker.crash = clean_detail(str(message["crash"]))  # no paths, addresses or secrets
        if isinstance(message.get("sent"), list):
            sent = {str(x) for x in message["sent"]}
            with self._lock:
                self.pending = [p for p in self.pending if p.get("from") not in sent]

    def _send(self, worker: _Worker, **message) -> None:
        line = (json.dumps(message, separators=(",", ":")) + "\n").encode()
        with contextlib.suppress(OSError, ValueError):
            worker.ctl.write(line)  # type: ignore[attr-defined]

    def _close(self, worker: _Worker) -> None:
        with contextlib.suppress(OSError, ValueError):
            worker.ctl.close()  # type: ignore[attr-defined]
        if self.worker is worker:
            self.worker = None

    def _record_end(self, worker: _Worker, why: str, detail: str | None, code) -> None:
        self.runs.append(
            {
                "at": iso(self.wall()),
                "event": "end",
                "worker": worker.number,
                "why": why,
                "detail": detail,
                "code": code,
                "up_s": int(time.monotonic() - worker.started),
            }
        )

    def _ended(self, worker: _Worker, code: int) -> bool:
        """The worker ended by itself. True when the supervisor ends too (a stop)."""
        up = time.monotonic() - worker.started
        self._close(worker)
        if code == EXIT_STOP:
            self._record_end(worker, "stopped", None, code)
            self._why = self._why or "stopped"
            log.info("worker %d stopped", worker.number)
            return True
        if code == EXIT_RESTART:
            self._record_end(worker, "stopped", "restart", code)
            self.last_exit, self._quick = None, 0
            self._start_at = time.monotonic()
            log.info("worker %d asked for a restart", worker.number)
            return False
        detail = worker.crash or exit_detail(code)
        self._record_end(worker, "crash", detail, code)
        self._restart_later(up, "crash", detail)
        return False

    def _hang(self, worker: _Worker) -> None:
        detail = worker.stuck or "no heartbeat"
        log.error(
            "worker %d: no heartbeat for %.0f s (%s); it is killed and started again",
            worker.number,
            self.hang_s,
            detail,
        )
        if sys.platform != "win32":  # its own stacks into its log first (faulthandler)
            with contextlib.suppress(OSError):
                os.kill(worker.proc.pid, signal.SIGUSR1)
                time.sleep(0.5)
        self._kill(worker)
        up = time.monotonic() - worker.started
        self._record_end(worker, "hang", detail, worker.proc.returncode)
        self._close(worker)
        self._restart_later(up, "hang", detail)

    def _restart_later(self, up: float, why: str, detail: str | None) -> None:
        self.last_exit = {"at": iso(self.wall()), "why": why, "detail": detail}
        if up >= self.quick_s:
            self._quick = 0
        delay = self.delays[min(self._quick, len(self.delays) - 1)]
        self._quick += 1
        self._start_at = time.monotonic() + delay
        log.warning("the worker ended (%s: %s); again in %g s", why, detail, delay)

    def _stop_worker(self, why: str) -> None:
        worker = self.worker
        if worker is None:
            return
        wait_s = self.stop_wait_s if why == "stopped" else min(self.stop_wait_s, QUICK_STOP_S)
        self._send(worker, stop=why)
        deadline = time.monotonic() + wait_s
        while worker.proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        if worker.proc.poll() is None:
            log.warning("worker %d did not stop within %.0f s: killed", worker.number, wait_s)
            self._kill(worker)
        self._record_end(worker, why, None, worker.proc.returncode)
        self._close(worker)

    @staticmethod
    def _kill(worker: _Worker) -> None:
        with contextlib.suppress(OSError):
            worker.proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            worker.proc.wait(timeout=10)

    def _paused(self, pause: dict) -> None:
        log.warning("the PC paused (asleep or frozen) from %s to %s", pause["from"], pause["to"])
        self.runs.append({"at": pause["to"], "event": "pause", **pause})
        with self._lock:
            self.pending.append(pause)
            del self.pending[:-PAUSES_KEEP]
        self.awake.hold()  # ask again after a sleep
        self._mark_at = -1e9  # and write the mark at once
        worker = self.worker
        if worker is not None:
            worker.last_beat = time.monotonic()  # it slept too: no hang for that
            self._send(worker, pause=pause)
