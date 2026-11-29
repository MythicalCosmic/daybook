"""Where people stood today (contract §12.3): the foot point of every person in every analysed
frame, counted on a ``gw`` × ``gh`` grid per camera since local midnight.

It lives only in the box's memory: a restart starts it again, and it never goes to Daybook.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable
from datetime import datetime

import numpy as np

GW, GH = 48, 27


def _local_midnight(t: float) -> datetime:
    return datetime.fromtimestamp(t).astimezone().replace(hour=0, minute=0, second=0, microsecond=0)


class Heatmaps:
    def __init__(self, gw: int = GW, gh: int = GH) -> None:
        self.gw, self.gh = gw, gh
        self._grids: dict[str, np.ndarray] = {}
        self._since: dict[str, datetime] = {}
        self._lock = threading.Lock()

    def _grid(self, key: str, t: float) -> np.ndarray:
        """The camera's grid for the local day of ``t``, a fresh one after midnight."""
        midnight = _local_midnight(t)
        grid = self._grids.get(key)
        if grid is None or self._since.get(key) != midnight:
            grid = self._grids[key] = np.zeros(self.gw * self.gh, np.int64)
            self._since[key] = midnight
        return grid

    def add(self, key: str, feet: Iterable[tuple[float, float]], t: float) -> None:
        """Count normalized foot points (x right, y down, 0..1) seen at wall time ``t``."""
        with self._lock:
            grid = self._grid(key, t)
            for x, y in feet:
                cx = min(self.gw - 1, max(0, int(x * self.gw)))
                cy = min(self.gh - 1, max(0, int(y * self.gh)))
                grid[cy * self.gw + cx] += 1

    def get(self, key: str, now: float) -> dict:
        """§12.3: the grid row by row from the top-left, its largest cell and since when."""
        with self._lock:
            grid = self._grid(key, now)
            return {
                "key": key,
                "since": self._since[key].isoformat(timespec="seconds"),
                "gw": self.gw,
                "gh": self.gh,
                "max": int(grid.max()) if grid.size else 0,
                "cells": grid.tolist(),
            }
