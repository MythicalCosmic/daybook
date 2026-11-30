"""What people's clothes look like, from the analysed picture.

- :func:`person_feature`: a colour feature per person for the tracker, so a person hidden for a
  moment is known again (:mod:`koz_agent.tracker`): hue × saturation histograms of the upper body
  (15–55 % of the box height) and the lower body (55–95 %) in the middle 60 % of the width, at
  16×32 pixels. Greys and blacks (no reliable hue) get bins of their own by brightness. Each half
  sums to 1.
- :class:`Backdrop`: the camera's empty scene, learnt from the stream (a running median of the
  pixels no one stands on), so the uniform below is judged on a person's own pixels, not on the
  white floor or wall behind them, and with the colour cast of the camera taken out.
- :func:`uniform_score`: how much of a person's upper body (20–60 % of the box height) is the
  company's uniform (contract §5.2 ``staff_uniform``, ``staff_uniform_extra``). The main colour must
  be there (at least ``MAIN_MIN``); the score is the share the uniform's colours cover. The analysis
  decides over several looks (:mod:`koz_agent.analysis`).

Colours only: no faces, no identities.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import cv2
import numpy as np

from .geometry import Box

H_BINS, S_BINS, V_BINS = 12, 3, 4
GREY_S, DARK_V = 40, 50  # below either, a pixel has no reliable hue
FEATURE_PATCH = (16, 32)  # width, height

BACKDROP_WIDTH = 160
BACKDROP_STEP = 3  # levels a pixel's backdrop moves towards the picture per update
BACKDROP_READY = 30  # updates before the backdrop is trusted (about 20 s at 1.5 a second)
FOREGROUND_DIFF = 28  # a pixel this far from the backdrop (any channel) is someone's
UNIFORM_PATCH = (16, 16)
MIN_FOREGROUND = 0.3  # share of the upper body that must be the person's own pixels
MAIN_MIN = 0.10

# The palette of §5.2: (hue, saturation, value) in OpenCV's units (H 0..179, S and V 0..255),
# after the camera's colour cast is taken out. ``v95`` is how bright the scene's bright parts are.
Hsv = tuple[np.ndarray, np.ndarray, np.ndarray]


def _white(h, s, v, v95):
    return (s < 45) & (v >= max(120.0, 0.62 * v95))


def _beige(h, s, v, v95):
    return (h >= 6) & (h <= 26) & (s >= 35) & (s <= 130) & (v >= 95)


def _light_blue(h, s, v, v95):
    return (h >= 88) & (h <= 112) & (s >= 40) & (s <= 150) & (v >= 120)


def _blue(h, s, v, v95):
    return (h >= 100) & (h <= 130) & (s >= 90) & (v >= 50)


def _green(h, s, v, v95):
    return (h >= 38) & (h <= 85) & (s >= 60) & (v >= 50)


def _turquoise(h, s, v, v95):
    return (h >= 80) & (h <= 98) & (s >= 60) & (v >= 70)


def _pink(h, s, v, v95):
    return (h >= 145) & (h <= 176) & (s >= 40) & (s <= 170) & (v >= 120)


def _burgundy(h, s, v, v95):
    return ((h >= 168) | (h <= 6)) & (s >= 80) & (v >= 40) & (v <= 150)


PALETTE: dict[str, Callable[..., np.ndarray]] = {
    "white": _white,
    "beige": _beige,
    "light_blue": _light_blue,
    "blue": _blue,
    "green": _green,
    "turquoise": _turquoise,
    "pink": _pink,
    "burgundy": _burgundy,
}


def person_feature(image: np.ndarray, box: Box) -> np.ndarray | None:
    """The person's colour feature (see the module), None for a box too small to tell."""
    crop = _crop(image, box, (0.2, 0.8), (0.15, 0.95))
    if crop is None:
        return None
    patch = cv2.resize(crop, FEATURE_PATCH, interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    half = FEATURE_PATCH[1] // 2
    return np.concatenate([_histogram(hsv[:half]), _histogram(hsv[half:])])


def _histogram(hsv: np.ndarray) -> np.ndarray:
    h = hsv[..., 0].ravel().astype(np.int32)
    s = hsv[..., 1].ravel().astype(np.int32)
    v = hsv[..., 2].ravel().astype(np.int32)
    grey = (s < GREY_S) | (v < DARK_V)
    chroma = ~grey
    hue_bin = np.minimum((h[chroma] * H_BINS) // 180, H_BINS - 1)
    sat_bin = np.minimum(((s[chroma] - GREY_S) * S_BINS) // (256 - GREY_S), S_BINS - 1)
    value_bin = np.minimum((v[grey] * V_BINS) // 256, V_BINS - 1)
    index = np.concatenate([hue_bin * S_BINS + sat_bin, H_BINS * S_BINS + value_bin])
    counts = np.bincount(index, minlength=H_BINS * S_BINS + V_BINS).astype(np.float32)
    total = counts.sum()
    return counts / total if total else counts


def _crop(
    image: np.ndarray, box: Box, xs: tuple[float, float], ys: tuple[float, float]
) -> np.ndarray | None:
    h, w = image.shape[:2]
    x1, y1, x2, y2 = box
    bw, bh = x2 - x1, y2 - y1
    if bw < 6 or bh < 12:
        return None
    cx1, cx2 = int(max(0, x1 + xs[0] * bw)), int(min(w, x1 + xs[1] * bw))
    cy1, cy2 = int(max(0, y1 + ys[0] * bh)), int(min(h, y1 + ys[1] * bh))
    if cx2 - cx1 < 3 or cy2 - cy1 < 4:
        return None
    return image[cy1:cy2, cx1:cx2]


class Backdrop:
    """A camera's empty scene at ``BACKDROP_WIDTH`` pixels wide (see the module)."""

    def __init__(self, width: int = BACKDROP_WIDTH) -> None:
        self.width = width
        self.image: np.ndarray | None = None  # int16, the backdrop
        self.updates = 0
        self.gains = np.ones(3, np.float32)  # the camera's colour cast, taken out
        self.v95 = 255.0
        self._scale = 1.0

    @property
    def ready(self) -> bool:
        return self.image is not None and self.updates >= BACKDROP_READY

    def update(self, picture: np.ndarray, boxes: Sequence[Box]) -> None:
        """Move the backdrop towards ``picture`` where no one stands (``boxes``, a bit larger)."""
        h, w = picture.shape[:2]
        scale = self.width / w
        small = cv2.resize(
            picture, (self.width, max(1, round(h * scale))), interpolation=cv2.INTER_AREA
        ).astype(np.int16)
        if self.image is None or self.image.shape != small.shape:
            self.image, self.updates, self._scale = small.copy(), 0, scale
            return
        free = np.ones(small.shape[:2], bool)
        for x1, y1, x2, y2 in boxes:
            pad_x, pad_y = 0.15 * (x2 - x1), 0.08 * (y2 - y1)
            free[
                max(0, int((y1 - pad_y) * scale)) : int((y2 + pad_y) * scale) + 1,
                max(0, int((x1 - pad_x) * scale)) : int((x2 + pad_x) * scale) + 1,
            ] = False
        step = np.clip(small - self.image, -BACKDROP_STEP, BACKDROP_STEP)
        self.image[free] += step[free]
        self.updates += 1
        if self.updates % 10 == 1:
            self._measure()

    def _measure(self) -> None:
        """The colour cast: what makes the scene's bright, nearly grey parts grey."""
        image = np.clip(self.image, 0, 255).astype(np.uint8)
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        v, s = hsv[..., 2], hsv[..., 1]
        self.v95 = float(np.percentile(v, 95))
        bright = v >= np.percentile(v, 85)
        neutral = bright & (s < 60)
        pick = image[neutral] if neutral.sum() >= 50 else image[bright]
        mean = pick.reshape(-1, 3).astype(np.float32).mean(axis=0)
        self.gains = (mean.mean() / np.maximum(mean, 1.0)).astype(np.float32)

    def foreground(self, picture: np.ndarray, box: Box, size: tuple[int, int]) -> np.ndarray:
        """Which pixels of the box's region (resized to ``size``) are not the backdrop."""
        h, w = picture.shape[:2]
        x1, y1, x2, y2 = (
            int(max(0, box[0])),
            int(max(0, box[1])),
            int(min(w, box[2])),
            int(min(h, box[3])),
        )
        s = self._scale
        bx1, by1 = int(x1 * s), int(y1 * s)
        bx2, by2 = max(bx1 + 1, round(x2 * s)), max(by1 + 1, round(y2 * s))
        back = np.clip(self.image[by1:by2, bx1:bx2], 0, 255).astype(np.uint8)
        if back.size == 0 or x2 <= x1 or y2 <= y1:
            return np.zeros((size[1], size[0]), bool)
        here = cv2.resize(
            picture[y1:y2, x1:x2], (back.shape[1], back.shape[0]), interpolation=cv2.INTER_AREA
        )
        differs = (
            np.abs(here.astype(np.int16) - back.astype(np.int16)).max(axis=2) > FOREGROUND_DIFF
        )
        return cv2.resize(differs.astype(np.uint8), size, interpolation=cv2.INTER_NEAREST).astype(
            bool
        )


def uniform_score(
    picture: np.ndarray, box: Box, backdrop: Backdrop, main: str, extra: str = ""
) -> float | None:
    """The share of the person's upper body in the uniform's colours (see the module); None when
    it cannot be told (no backdrop yet, too small, too little of the person in view)."""
    if not backdrop.ready or main not in PALETTE:
        return None
    x1, y1, x2, y2 = box
    bh = y2 - y1
    region = (x1, y1 + 0.20 * bh, x2, y1 + 0.60 * bh)
    crop = _crop(picture, box, (0.0, 1.0), (0.20, 0.60))
    if crop is None:
        return None
    patch = cv2.resize(crop, UNIFORM_PATCH, interpolation=cv2.INTER_AREA).astype(np.float32)
    patch = np.clip(patch * backdrop.gains, 0, 255).astype(np.uint8)
    own = backdrop.foreground(picture, region, UNIFORM_PATCH)
    count = int(own.sum())
    if count < MIN_FOREGROUND * own.size:
        return None
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV).astype(np.int32)
    h, s, v = hsv[..., 0][own], hsv[..., 1][own], hsv[..., 2][own]
    main_share = float(PALETTE[main](h, s, v, backdrop.v95).sum()) / count
    if main_share < MAIN_MIN:
        return 0.0
    if extra and extra in PALETTE and extra != main:
        both = PALETTE[main](h, s, v, backdrop.v95) | PALETTE[extra](h, s, v, backdrop.v95)
        return float(both.sum()) / count
    return main_share
