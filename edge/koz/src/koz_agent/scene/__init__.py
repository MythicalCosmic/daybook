"""The generated scene (``sim``): a flat illustration of a pharmacy seen by two ceiling cameras.

``sim:counter`` sees the counter (role ``counter``) and ``sim:door`` the entrance (role
``entrance``). Both look at one shared ``World``, advanced to the clock's time, so a customer who
comes in through the door later queues at the counter. The scene knows the exact box of every
figure, which the ``sim`` detector returns.

For trying a camera wall, ``sim_cameras(n)`` gives n cameras: pairs (counter, door) of further
pharmacies (``sim:cam-03``, ``sim:cam-04``, …), each pair its own world with another seed and
another moment of the scene's loop, so the wall never moves in step.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np

from ..frames import Detection
from .render import Renderer
from .scripts import SCRIPTS
from .world import World

SCENES = tuple(SCRIPTS)

# key → (view, name, role)
CAMERAS: dict[str, tuple[str, str, str]] = {
    "sim:counter": ("counter", "Kassa", "counter"),
    "sim:door": ("door", "Kirish", "entrance"),
}
MAX_SIM_CAMERAS = 64
WORLD_SEED_STEP = 7  # seed of the k-th further pharmacy: seed + k × 7
WORLD_TIME_STEP_S = 41.0  # and k × 41 s further into the scene's loop

# view → zones that fit it
_ZONES: dict[str, list[dict]] = {
    "counter": [
        {
            "id": "q1",
            "kind": "queue",
            "points": [[0.02, 0.62], [0.98, 0.62], [0.99, 0.995], [0.01, 0.995]],
        },
        {
            "id": "s1",
            "kind": "staff",
            "points": [[0.02, 0.33], [0.98, 0.33], [0.98, 0.5], [0.02, 0.5]],
        },
        {
            "id": "m1",
            "kind": "mask",
            "points": [[0.236, 0.408], [0.284, 0.408], [0.284, 0.48], [0.236, 0.48]],
        },
        {
            "id": "m2",
            "kind": "mask",
            "points": [[0.716, 0.408], [0.764, 0.408], [0.764, 0.48], [0.716, 0.48]],
        },
    ],
    "door": [
        {"id": "l1", "kind": "line", "points": [[0.22, 0.64], [0.78, 0.64]], "in": "right"},
        {
            "id": "f1",
            "kind": "floor",
            "points": [[0.02, 0.46], [0.98, 0.46], [0.98, 0.995], [0.02, 0.995]],
        },
    ],
}


@dataclass(frozen=True)
class SimCamera:
    key: str
    view: str  # "counter" or "door"
    name: str
    role: str
    world: int  # which pharmacy: 0 is the classic pair


def sim_cameras(count: int = 2) -> list[SimCamera]:
    """The first ``count`` cameras of the generated scene (1–64): ``sim:counter``, ``sim:door``,
    then ``sim:cam-03`` (Kassa 2), ``sim:cam-04`` (Kirish 2), … Keys depend only on the index."""
    count = max(1, min(MAX_SIM_CAMERAS, int(count)))
    classic = list(CAMERAS.items())
    cameras = []
    for index in range(count):
        world = index // 2
        base_key, (view, base_name, role) = classic[index % 2]
        key = base_key if index < 2 else f"sim:cam-{index + 1:02d}"
        name = base_name if world == 0 else f"{base_name} {world + 1}"
        cameras.append(SimCamera(key=key, view=view, name=name, role=role, world=world))
    return cameras


def suggest_zones(count: int = 2) -> dict[str, dict]:
    """Zone JSON (contract §4) that fits the scene, per camera, with its role and name."""
    return {
        cam.key: {"name": cam.name, "role": cam.role, "zones": [dict(z) for z in _ZONES[cam.view]]}
        for cam in sim_cameras(count)
    }


def sim_camera(key: str) -> SimCamera | None:
    """The camera behind a sim key, whatever the wall's size."""
    return next((cam for cam in sim_cameras(MAX_SIM_CAMERAS) if cam.key == key), None)


class Scene:
    """One world seen by both cameras. Thread-safe; frames are rendered for a wall time."""

    def __init__(self, scene: str, seed: int, start: float) -> None:
        self.world = World(scene, seed)
        self.start = start
        self.renderer = Renderer()
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        return self.world.scene

    def scene_time(self, t_wall: float) -> float:
        return max(0.0, t_wall - self.start)

    def frame(self, key: str, t_wall: float) -> tuple[np.ndarray, list[Detection]]:
        view, name, _role = CAMERAS[key]
        return self.frame_view(view, name, t_wall)

    def frame_view(self, view: str, name: str, t_wall: float) -> tuple[np.ndarray, list[Detection]]:
        with self._lock:
            self.world.advance_to(self.scene_time(t_wall))
            return self.renderer.render(self.world, view, t_wall, name.upper())

    def phase(self, t_wall: float) -> str:
        return self.world.script.phase(self.scene_time(t_wall))
