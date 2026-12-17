"""The network lanes of the box (contract §14.8) and what keeps them from waiting on each other.

The box talks to Daybook on three threads, so one slow thing never holds the others:

- ``control``: ``cameras/``, ``config/``, ``live/``, ``jobs/`` and starting or stopping the video;
- ``pictures``: ``frames/`` of the watched cameras, only the latest picture of each;
- ``bulk``: snapshots (with the NVR's picture), ``events/`` and ``stats/``.

Each lane keeps its own state and its own pause after an ``OfflineError``. ``Stopper`` runs what
may take a while to stop (a video push waits for its ffmpeg) on threads of its own, so the control
lane never waits for it.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable

log = logging.getLogger(__name__)

LANES = ("control", "pictures", "bulk")


class Lane:
    """One lane's state, for the status page: ``starting``, ``ok``, ``offline``, ``error``,
    ``revoked`` or ``not_paired``; ``offline_until``: its pause after an ``OfflineError``."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.state = "starting"
        self.error: str | None = None
        self.offline_until = 0.0
        self.last_ok: float | None = None

    def as_json(self) -> dict:
        return {"state": self.state, "error": self.error}


class Turns:
    """When each loop of the worker last turned (``time.monotonic``), so the heartbeat can tell a
    loop that is stuck (§14.1). A long step stamps its loop between items too (``turned``)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._at: dict[str, float] = {}

    def turned(self, name: str) -> None:
        self._at[name] = time.monotonic()  # one dict store: atomic, no lock needed

    def forget(self, name: str) -> None:
        with self._lock:
            self._at.pop(name, None)

    def snapshot(self) -> dict[str, float]:
        with self._lock:
            return dict(self._at)


class Stopper:
    """Stops things on threads of its own. ``adopt`` gives an object (a video push) a ``stop`` that
    returns at once and runs the real one in the background; ``join`` waits for what is still
    stopping (the end of a run)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []

    def adopt(self, thing) -> None:
        if getattr(thing, "_koz_stops_later", False) or not callable(getattr(thing, "stop", None)):
            return
        blocking = thing.stop
        name = str(getattr(thing, "key", "") or type(thing).__name__)

        def stop_later(*args, **kwargs) -> None:
            if kwargs.get("wait"):  # a caller that asks to wait (the end of a run) waits
                blocking(*args, **kwargs)
                return
            self.submit(lambda: blocking(*args, **kwargs), name)

        try:
            thing.stop = stop_later
            thing._koz_stops_later = True
        except AttributeError:  # an object that can't take it (slots): its own stop stays
            return

    def adopt_all(self, things: Iterable) -> None:
        for thing in things:
            self.adopt(thing)

    def submit(self, work: Callable[[], object], name: str = "") -> None:
        def run() -> None:
            try:
                work()
            except Exception:  # a stop that fails must not take anything else down
                log.exception("stopping %s failed", name or "something")

        thread = threading.Thread(target=run, name=f"koz-stop-{name}"[:40], daemon=True)
        with self._lock:
            self._threads = [t for t in self._threads if t.is_alive()]
            self._threads.append(thread)
        thread.start()

    @property
    def busy(self) -> int:
        with self._lock:
            return sum(1 for t in self._threads if t.is_alive())

    def join(self, timeout: float = 10.0) -> None:
        deadline = time.monotonic() + timeout
        with self._lock:
            threads = list(self._threads)
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))


def pushes_in(video: dict) -> list:
    """Every push in the agent's ``video`` map, whatever shape it has: one push per camera, or a
    map of qualities per camera."""
    found = []
    for value in list(video.values()):
        if isinstance(value, dict):
            found.extend(v for v in value.values() if callable(getattr(v, "stop", None)))
        elif callable(getattr(value, "stop", None)):
            found.append(value)
    return found
