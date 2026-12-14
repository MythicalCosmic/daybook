"""A camera's role from its name (docs/KOZ.md §4): NVRs name channels after what they show
("kassa 1", "sklad kirish", "zal 2"), in Uzbek, Russian or English.

    role_for_name("Kassa 2")        -> "counter"
    role_for_name("sklad kirish")   -> "storeroom" (a storeroom's door is still the storeroom)
    role_for_name("Camera 01")      -> "other"

A word matches when it starts with one of a role's stems; the roles are tried in the order below
and the first that matches wins.
"""

from __future__ import annotations

import re

from apps.vision.models import Camera

ROLE_STEMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        Camera.Role.STOREROOM,
        ("sklad", "ombor", "склад", "storeroom", "storage", "stock", "warehouse"),
    ),
    (Camera.Role.COUNTER, ("kassa", "касс", "cash", "till", "counter", "prilavka", "прилав")),
    (Camera.Role.ENTRANCE, ("kirish", "eshik", "vxod", "вход", "entr", "door")),
    (Camera.Role.FLOOR, ("zal", "sotuv", "savdo", "parf", "зал", "hall", "floor", "shop")),
)
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


def role_for_name(name: str) -> str:
    words = [word.lower() for word in _WORD.findall(name or "")]
    for role, stems in ROLE_STEMS:
        if any(word.startswith(stem) for word in words for stem in stems):
            return str(role)
    return str(Camera.Role.OTHER)
