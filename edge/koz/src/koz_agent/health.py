"""What the box says of itself in every ``live/`` (``agent.health``, docs/KOZ.md §14.5).

``Supervision`` is what the supervisor told this worker: when the supervisor started, how many
times it started the worker again, the last stop before this worker, the PC's pauses not sent to
Daybook yet, whether it runs in the background and keeps the PC awake. A pause is reported until
a ``live/`` answers 200, then dropped (the supervisor is told, so the next worker doesn't send it
again); ``last_exit`` is reported for the life of this worker.
"""

from __future__ import annotations

import threading
import time

PAUSES_KEEP = 10


class Supervision:
    def __init__(
        self,
        *,
        started: float | None = None,
        restarts: int = 0,
        last_exit: dict | None = None,
        paused: list[dict] | None = None,
        background: bool = False,
        awake: bool = False,
        supervised: bool = False,
    ) -> None:
        self.worker_started = time.time()
        self.started = float(started) if started else self.worker_started
        self.restarts = max(0, int(restarts or 0))
        self.last_exit = last_exit if isinstance(last_exit, dict) else None
        self.background = bool(background)
        self.awake = bool(awake)
        self.supervised = supervised
        self._lock = threading.Lock()
        self._paused: list[dict] = []
        for pause in paused or []:
            self.add_pause(pause)

    @classmethod
    def from_info(cls, info: dict) -> Supervision:
        return cls(
            started=info.get("started"),
            restarts=info.get("restarts") or 0,
            last_exit=info.get("last_exit"),
            paused=info.get("paused") or [],
            background=bool(info.get("background")),
            awake=bool(info.get("awake")),
            supervised=True,
        )

    def add_pause(self, pause: dict) -> None:
        if not isinstance(pause, dict) or not pause.get("from") or not pause.get("to"):
            return
        entry = {"from": str(pause["from"]), "to": str(pause["to"])}
        with self._lock:
            if entry not in self._paused:
                self._paused.append(entry)
            del self._paused[:-PAUSES_KEEP]

    def paused(self) -> list[dict]:
        with self._lock:
            return [dict(p) for p in self._paused]

    def sent(self, pauses: list[dict]) -> list[str]:
        """A ``live/`` with these pauses got its 200: drop them. Returns their ``from``."""
        with self._lock:
            self._paused = [p for p in self._paused if p not in pauses]
        return [p["from"] for p in pauses]
