"""What the box says of itself in every ``live/`` (``agent.health``, docs/KOZ.md §14.5).

``payload`` builds it, cheaply: the PC's name, threads and OS are probed once, the memory at most
every 5 s; the rest the agent already knows.

``Supervision`` is what the supervisor told this worker: when the supervisor started, how many
times it started the worker again, the last stop before this worker, the PC's pauses not sent to
Daybook yet, whether it runs in the background and keeps the PC awake. A pause is reported until
a ``live/`` answers 200, then dropped (the supervisor is told, so the next worker doesn't send it
again); ``last_exit`` is reported for the life of this worker.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

PAUSES_KEEP = 10
MEMORY_EVERY_S = 5.0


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
        self.on_sent: Callable[[list[str]], object] | None = None  # tells the supervisor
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
        """A ``live/`` with these pauses got its 200: drop them (and tell the supervisor, so
        the next worker doesn't send them again). Returns their ``from``."""
        if not pauses:
            return []
        with self._lock:
            self._paused = [p for p in self._paused if p not in pauses]
        froms = [p["from"] for p in pauses]
        if self.on_sent is not None:
            self.on_sent(froms)
        return froms


_MEMORY: dict = {"at": -1e9, "value": (None, None, None)}


def _memory() -> tuple[int | None, int | None, int | None]:
    """(this process, the PC's free, the PC's total) in MB, measured at most every 5 s."""
    from .hardware import memory, process_memory

    now = time.monotonic()
    if now - _MEMORY["at"] >= MEMORY_EVERY_S:
        total, free = memory()
        mine = process_memory()
        mb = 2**20
        _MEMORY["value"] = tuple(None if v is None else round(v / mb) for v in (mine, free, total))
        _MEMORY["at"] = now
    return _MEMORY["value"]


def _model(name: str | None) -> str | None:
    """``yolox-s`` → ``yolox_s``, as §14.5 writes the models."""
    return name.replace("-", "_") if name else None


def payload(
    supervision: Supervision,
    *,
    hardware: dict | None,
    budget: float,
    analysed: int,
    decoding: int,
    cameras: int,
) -> dict:
    """``agent.health`` of ``live/`` (§14.5), keys exactly as the contract has them."""
    from .hardware import detect, os_label

    pc = detect()
    hw = hardware or {}
    engine = hw.get("engine")
    measured = {
        f"yolox_{key.split('-', 1)[1]}": round(float(rate), 1)
        for key, rate in (hw.get("measured") or {}).items()
        if engine and key.startswith(f"{engine}-")
    }
    mine, free, total = _memory()
    now = time.time()
    return {
        "up_s": max(0, int(now - supervision.started)),
        "worker_up_s": max(0, int(now - supervision.worker_started)),
        "restarts": supervision.restarts,
        "last_exit": supervision.last_exit,
        "paused": supervision.paused(),
        "ram_mb": mine,
        "ram_free_mb": free,
        "ram_total_mb": total,
        "cpu_name": pc.cpu,
        "threads": pc.threads,
        "engine": engine,
        "adapter": hw.get("adapter"),
        "model": _model(hw.get("model")),
        "precise": _model(hw.get("precise")),
        "measured": measured,
        "budget": round(float(budget), 1),
        "analysed": analysed,
        "decoding": decoding,
        "cameras": cameras,
        "os": os_label(),
        "background": supervision.background,
        "awake": supervision.awake,
    }
