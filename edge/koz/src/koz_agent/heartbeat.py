"""The worker's side of the supervisor (docs/KOZ.md §14.1): its two pipes and its heartbeat.

- ``WorkerLink``: what the supervisor said when it started this worker (``KOZ_SUPERVISOR``), a
  pipe to write to (beats, a loop that stopped, the error it ends with, the pauses it sent) and
  one to read from (pauses, keep-awake, stop; its end means the supervisor is gone).
- ``Heart``: a beat every second while each loop of the worker turned in the last 60 s. A loop
  that stops: all threads' stacks into the log (``faulthandler``), the supervisor told which
  loop, and no beat until it turns again (after 90 s without one the supervisor kills the
  worker). A safety net for a process frozen as a whole: ``faulthandler`` dumps the stacks by
  itself (``logs/koz-hang.txt``) when the heart has not beaten for 75 s.
- ``clean_detail``: an error's last line for ``runs.jsonl`` and Daybook, without paths,
  addresses or secrets.
"""

from __future__ import annotations

import contextlib
import faulthandler
import json
import logging
import os
import re
import signal
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .logutil import redact

log = logging.getLogger(__name__)

ENV = "KOZ_SUPERVISOR"
BEAT_S = 1.0
STUCK_S = 60.0  # a loop that has not turned for this long is stuck
FROZEN_DUMP_S = 75.0  # faulthandler's own dump when even the heart stopped (before the 90 s kill)
REARM_S = 20.0  # its fuse is set again this often while all is well (each time a C thread)
STARTUP_S = 300.0  # the start (the detector measured, the models loaded) may take this long

_WIN_PATH = re.compile(r"(?:\b[A-Za-z]:\\|\\\\)[^\s'\"<>|]*")
_POSIX_PATH = re.compile(r"(?<![\w.:/])/(?:[^\s/'\"<>]+/)+[^\s'\"<>]*")
_ADDRESS = re.compile(r"\b0x[0-9a-fA-F]{6,}\b")
_THREAD = re.compile(r"(?i)thread 0x([0-9a-f]+)")


def clean_detail(text: str, limit: int = 200) -> str:
    """The last line of an error, without file paths, memory addresses or secrets."""
    lines = [line.strip() for line in str(text).splitlines() if line.strip()]
    line = lines[-1] if lines else ""
    line = _WIN_PATH.sub("…", line)
    line = _POSIX_PATH.sub("…", line)
    line = _ADDRESS.sub("0x…", line)
    return redact(line)[:limit]


def crash_detail(exc: BaseException) -> str:
    said = str(exc)
    return clean_detail(f"{type(exc).__name__}: {said}" if said else type(exc).__name__)


def dump_stacks(reason: str) -> None:
    """Every thread's stack into the log, named (faulthandler writes to a file of its own)."""
    names = {thread.ident: thread.name for thread in threading.enumerate()}
    try:
        with tempfile.TemporaryFile() as fh:
            faulthandler.dump_traceback(file=fh, all_threads=True)
            fh.seek(0)
            text = fh.read().decode("utf-8", "replace")
    except (OSError, ValueError) as exc:
        log.error("%s (no stacks: %s)", reason, exc)
        return

    def named(match: re.Match) -> str:
        name = names.get(int(match.group(1), 16))
        return f"{match.group(0)} ({name})" if name else match.group(0)

    log.error("%s; the threads' stacks:\n%s", reason, _THREAD.sub(named, text).rstrip())


class WorkerLink:
    def __init__(self, info: dict) -> None:
        self.info = info
        beat, ctl = (int(x) for x in info["pipe"])
        if info.get("handles"):  # Windows passes the pipes' handles
            import msvcrt

            beat = msvcrt.open_osfhandle(beat, os.O_WRONLY)
            ctl = msvcrt.open_osfhandle(ctl, os.O_RDONLY)
        for fd in (beat, ctl):
            with contextlib.suppress(OSError):
                os.set_inheritable(fd, False)  # never passed on to ffmpeg & co
        self._out = os.fdopen(beat, "wb", buffering=0)
        self._in = os.fdopen(ctl, "rb", buffering=0)
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls) -> WorkerLink | None:
        raw = os.environ.pop(ENV, None)  # not passed on to the processes the worker starts
        if not raw:
            return None
        try:
            info = json.loads(raw)
            return cls(info) if isinstance(info, dict) and info.get("pipe") else None
        except (ValueError, OSError, TypeError) as exc:
            log.error("cannot talk to the supervisor: %s", exc)
            return None

    def send(self, **message) -> bool:
        line = (json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        with self._lock:
            try:
                self._out.write(line)
                return True
            except (OSError, ValueError):  # the supervisor is gone
                return False

    def listen(self, on_message: Callable[[dict], None]) -> threading.Thread:
        """Read the supervisor's messages on a thread; ``{"eof": True}`` when it is gone."""

        def run() -> None:
            buffer = b""
            while True:
                try:
                    chunk = self._in.read(4096)
                except (OSError, ValueError):
                    chunk = b""
                if not chunk:
                    on_message({"eof": True})
                    return
                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(message, dict):
                        on_message(message)

        thread = threading.Thread(target=run, name="koz-supervisor-link", daemon=True)
        thread.start()
        return thread

    def close(self) -> None:
        """Close the beats' pipe. The supervisor's pipe stays open until the process ends: on
        Windows, closing a pipe that the listening thread is reading waits for that read (the C
        runtime holds the descriptor's lock), so a worker that asked for a restart hung until the
        supervisor gave it up as stuck."""
        with contextlib.suppress(OSError, ValueError):
            self._out.close()


class Heart:
    def __init__(
        self,
        link: WorkerLink,
        *,
        interval: float = BEAT_S,
        stuck_s: float = STUCK_S,
        frozen_file: Path | None = None,
    ) -> None:
        self.link = link
        self.interval = interval
        self.stuck_s = stuck_s
        self._sources: list[Callable[[], dict[str, float]]] = []
        self._own: dict[str, tuple[float, float]] = {}  # name -> (last turn, limit)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._frozen = None
        if frozen_file is not None:
            with contextlib.suppress(OSError):
                frozen_file.parent.mkdir(parents=True, exist_ok=True)
                if frozen_file.exists() and frozen_file.stat().st_size > 1_000_000:
                    frozen_file.unlink()
                self._frozen = open(frozen_file, "a", encoding="utf-8")  # noqa: SIM115
        self.beats = 0

    def watch(self, turns: Callable[[], dict[str, float]]) -> None:
        """A source of loops to watch: ``{name: when it last turned (time.monotonic)}``."""
        self._sources.append(turns)

    def stamp(self, name: str, limit: float | None = None) -> None:
        self._own[name] = (time.monotonic(), limit or self.stuck_s)

    def forget(self, name: str) -> None:
        self._own.pop(name, None)

    def stuck(self) -> str | None:
        """The first loop that has not turned within its limit, or None."""
        now = time.monotonic()
        for name, (at, limit) in list(self._own.items()):
            if now - at > limit:
                return name
        for turns in self._sources:
            try:
                found = turns()
            except Exception:  # a source that fails is not a loop that stopped
                continue
            for name, at in found.items():
                if now - at > self.stuck_s:
                    return name
        return None

    def start(self) -> None:
        if self._frozen is not None:
            with contextlib.suppress(OSError, ValueError, RuntimeError):
                faulthandler.enable(file=self._frozen, all_threads=True)  # a fatal error too
                if hasattr(signal, "SIGUSR1"):  # the supervisor asks for them before a kill
                    faulthandler.register(signal.SIGUSR1, file=self._frozen, all_threads=True)
        self._thread = threading.Thread(target=self._run, name="koz-heart", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._frozen is not None:
            with contextlib.suppress(Exception):
                faulthandler.cancel_dump_traceback_later()

    def _run(self) -> None:
        told: str | None = None
        armed = -1e9
        while not self._stop.wait(self.interval):
            stuck = self.stuck()
            if stuck is None:
                if self.link.send(beat=1):
                    self.beats += 1
                told = None
                now = time.monotonic()
                if self._frozen is not None and now - armed >= REARM_S:
                    armed = now
                    with contextlib.suppress(Exception):
                        faulthandler.dump_traceback_later(FROZEN_DUMP_S, file=self._frozen)
            elif stuck != told:
                told = stuck
                dump_stacks(f"the {stuck} loop has not turned for {self.stuck_s:g} s")
                self.link.send(stuck=stuck)
