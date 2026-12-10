"""What the Windows build needs besides the code, made at build time so nothing binary is committed:

- the three YOLOX models, downloaded from Megvii's pinned release and checked by SHA-256 with
  ``koz_agent.model`` (they ship in the installer: the pharmacy PC never fetches them);
- ``koz.ico``, the Ko‘z eye of the status page's favicon, drawn with OpenCV at 16, 24, 32, 48 and
  256 pixels.

``python build_assets.py <folder>`` makes both in that folder (``models/`` and ``koz.ico``); the
PyInstaller spec calls ``build_assets`` itself.
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import cv2
import numpy as np

TEAL = (0x88, 0x94, 0x0D)  # #0D9488 in BGR
WHITE = (255, 255, 255)
SIZES = (16, 24, 32, 48, 256)


def fetch_models(folder: Path) -> list[Path]:
    """The models in ``folder/models``, downloaded once and checked against their pinned SHA-256."""
    from koz_agent.model import MODELS, ensure_model

    return [ensure_model(folder, name=name) for name in MODELS]


def _bezier(p0, p1, p2, p3, steps: int = 48) -> np.ndarray:
    t = np.linspace(0.0, 1.0, steps)[:, None]
    p0, p1, p2, p3 = (np.array(p, np.float64) for p in (p0, p1, p2, p3))
    return (1 - t) ** 3 * p0 + 3 * (1 - t) ** 2 * t * p1 + 3 * (1 - t) * t**2 * p2 + t**3 * p3


def draw_icon(size: int) -> np.ndarray:
    """The favicon (a 32-unit square: teal rounded square, a white eye, a teal iris with a white
    glint) as BGRA, drawn 8 times larger and scaled down for smooth edges."""
    big = size * 8
    unit = big / 32.0
    colour = np.full((big, big, 3), TEAL, np.uint8)  # teal to the edge: no dark fringe
    alpha = np.zeros((big, big), np.uint8)
    radius = round(9 * unit)
    cv2.rectangle(alpha, (radius, 0), (big - radius, big), 255, -1)
    cv2.rectangle(alpha, (0, radius), (big, big - radius), 255, -1)
    for cx in (radius, big - radius - 1):
        for cy in (radius, big - radius - 1):
            cv2.circle(alpha, (cx, cy), radius, 255, -1, cv2.LINE_AA)
    # The eye: M5 16 c3-5.5 7-8 11-8 s8 2.5 11 8 c-3 5.5-7 8-11 8 s-8-2.5-11-8 z
    outline = np.concatenate(
        [
            _bezier((5, 16), (8, 10.5), (12, 8), (16, 8)),
            _bezier((16, 8), (20, 8), (24, 10.5), (27, 16)),
            _bezier((27, 16), (24, 21.5), (20, 24), (16, 24)),
            _bezier((16, 24), (12, 24), (8, 21.5), (5, 16)),
        ]
    )
    points = np.round(outline * unit).astype(np.int32)
    cv2.fillPoly(colour, [points], WHITE, cv2.LINE_AA)
    cv2.circle(colour, (int(16 * unit), int(16 * unit)), int(4.6 * unit), TEAL, -1, cv2.LINE_AA)
    cv2.circle(
        colour, (int(17.6 * unit), int(14.4 * unit)), int(1.5 * unit), WHITE, -1, cv2.LINE_AA
    )
    image = np.dstack([colour, alpha])
    return cv2.resize(image, (size, size), interpolation=cv2.INTER_AREA)


def _dib(image: np.ndarray) -> bytes:
    """An icon image as a 32-bit DIB: the header with twice the height, the BGRA rows bottom-up,
    then the 1-bit AND mask (all zero: the alpha says it all)."""
    h, w = image.shape[:2]
    header = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    pixels = np.ascontiguousarray(image[::-1]).tobytes()
    mask_row = ((w + 31) // 32) * 4
    return header + pixels + bytes(mask_row * h)


def write_icon(path: Path) -> Path:
    """``koz.ico``: small sizes as DIBs, 256 px as PNG (what Windows Vista and later read)."""
    images = []
    for size in SIZES:
        image = draw_icon(size)
        if size >= 256:
            ok, png = cv2.imencode(".png", image)
            if not ok:
                raise RuntimeError("OpenCV could not encode the icon as PNG")
            images.append((size, png.tobytes()))
        else:
            images.append((size, _dib(image)))
    offset = 6 + 16 * len(images)
    directory, blobs = [], []
    for size, blob in images:
        side = 0 if size >= 256 else size
        directory.append(struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(blob), offset))
        blobs.append(blob)
        offset += len(blob)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<HHH", 0, 1, len(images)) + b"".join(directory + blobs))
    return path


def build_assets(folder: Path) -> tuple[list[Path], Path]:
    return fetch_models(folder), write_icon(folder / "koz.ico")


if __name__ == "__main__":
    models, icon = build_assets(Path(sys.argv[1] if len(sys.argv) > 1 else "build"))
    for path in [*models, icon]:
        print(f"{path} ({path.stat().st_size:,} bytes)")
