"""One inference budget shared by every camera, so the PC stays cool.

No camera is analysed more often than its rate, and all of them together never more than
``max_per_s`` times a second (default 6). When the budget is short, the cameras that are due share
it in proportion to their rates (start-time fair queuing: each camera's virtual tag grows by
1/rate per turn, the smallest tag goes next, and a camera that sat out never banks turns), so the
one in focus on a wall (12/s) is analysed more often than the tiles (8/s). Equal rates take turns.

A camera's ``cost`` is what one of its analyses takes from the budget: a counter camera on the
precise model (YOLOX-s, about 3.8 times the work of YOLOX-tiny) costs that much more.
"""

from __future__ import annotations

from collections.abc import Callable


class InferenceScheduler:
    def __init__(self, max_per_s: float = 6.0) -> None:
        self.max_per_s = max(0.1, float(max_per_s))
        self._fps: dict[str, float] = {}
        self._cost: dict[str, float] = {}
        self._order: list[str] = []
        self._due: dict[str, float] = {}
        self._tag: dict[str, float] = {}  # virtual start tags (fair shares)
        self._vnow = 0.0
        self._next_global = 0.0
        self._cursor = 0

    def set_cameras(
        self, fps_by_key: dict[str, float], cost_by_key: dict[str, float] | None = None
    ) -> None:
        """Which cameras to analyse, at what rate and cost (1 by default); others are dropped."""
        self._fps = {k: max(0.1, float(v)) for k, v in fps_by_key.items() if v and v > 0}
        self._cost = {k: max(0.1, float((cost_by_key or {}).get(k, 1.0))) for k in self._fps}
        self._order = sorted(self._fps)
        self._due = {k: self._due.get(k, 0.0) for k in self._order}
        self._tag = {k: self._tag.get(k, 0.0) for k in self._order}
        self._cursor %= max(1, len(self._order))

    @property
    def cameras(self) -> list[str]:
        return list(self._order)

    def next(self, now: float, ready: Callable[[str], bool] = lambda _k: True) -> str | None:
        """The camera to analyse now, or None. ``ready`` says whether a camera has a new frame."""
        if not self._order or now < self._next_global:
            return None
        n = len(self._order)
        best, best_i, best_tag = None, 0, 0.0
        for i in range(n):
            key = self._order[(self._cursor + i) % n]
            if now < self._due[key]:
                continue
            # a camera that sat out (no new frames) starts again at the virtual clock, but one
            # that only waited for its own rhythm keeps its place: at most two turns of slack
            tag = max(self._tag[key], self._vnow - 2.0 / self._fps[key])
            if (best is None or tag < best_tag - 1e-12) and ready(key):
                best, best_i, best_tag = key, i, tag
        if best is None:
            return None
        self._cursor = (self._cursor + best_i + 1) % n
        self._vnow = best_tag
        self._tag[best] = best_tag + 1.0 / self._fps[best]
        period = 1.0 / self._fps[best]
        # keep a steady rhythm, but never bank up turns after a pause
        base = self._due[best] if now - self._due[best] < period else now
        self._due[best] = base + period
        self._next_global = now + self._cost.get(best, 1.0) / self.max_per_s
        return best

    def wait_hint(self, now: float) -> float:
        """Seconds until something could be due (for sleeping)."""
        if not self._order:
            return 0.5
        soonest = min(self._due.values())
        return max(0.0, max(soonest, self._next_global) - now)
