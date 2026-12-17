"""The people's boxes drawn into live video (docs/KOZ.md §13.3).

They look like the dashboard's own (dashboard/src/modules/vision/lib/look.ts and LiveFrame): a
rounded box over a soft dark edge with a faint tint, in the customer's peach, the pharmacist's mint
(no word) or, on a camera without a pharmacist zone, a calm sky blue for anyone without a wait. A
customer waiting in a queue zone gets a small dark pill above the box with the wait (``0:45``),
white, amber from half the queue rule and coral from the rule, when the box turns coral too. Pills
never cover each other: the longest wait is placed first, another steps up, aside or into its box
(with a thin leader when it moved away), as the dashboard's lib/labels.ts does. Nothing else is
written, and zones are not drawn (the dashboard draws them, under its switches).

Sizes follow the picture (a 2 px line at 960 px wide, 1.5 at 480), and boxes are drawn with
sub-pixel precision, so they glide instead of stepping a pixel at a time.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np

from .draw import hexc

CUSTOMER = hexc("#ffc58a")
STAFF = hexc("#7fd6aa")
NEUTRAL = hexc("#a9d6ff")  # nobody can be told apart on this camera (no pharmacist zone)
WAIT_CALM = hexc("#ffffff")
WAIT_LONG = hexc("#ffd36b")  # from half the queue rule
WAIT_OVER = hexc("#ff8466")  # from the rule
EDGE = (0, 0, 0)
EDGE_ALPHA = 0.38
TINT_ALPHA = 0.08
PILL = hexc("#100d0a")
PILL_ALPHA = 0.72
LEADER_ALPHA = 0.85

SHIFT = 4  # sub-pixel bits for OpenCV's drawing
_ONE = 1 << SHIFT
_ARC = 7  # points per rounded corner


@dataclass(frozen=True)
class Look:
    """Sizes for a picture ``width`` pixels wide: the dashboard's at 960 px (the camera in
    focus), its compact ones at 480 (a tile), and in between for a camera whose own picture is
    narrower than 960 (a 640 px sub-stream)."""

    width: int

    @property
    def k(self) -> float:  # 0 at 480 px, 1 at 960
        return min(1.0, max(0.0, (self.width - 480) / 480))

    @property
    def stroke(self) -> int:
        return 2

    @property
    def stroke_alpha(self) -> float:
        # A 2 px line at 960; at 480 a 2 px line a little lighter reads as the dashboard's 1.5
        # (a 1 px coloured line would lose its colour to H.264's half-size chroma).
        return 0.8 + 0.2 * self.k

    @property
    def edge(self) -> int:
        return round(4 + self.k)

    def radius(self, box_w: float) -> float:
        return min(12 * self.width / 1000, box_w * 0.14)

    @property
    def font(self) -> int:
        return 9 if self.width < 400 else round(10 + 3 * self.k)

    @property
    def weight(self) -> int:
        return 600

    @property
    def pill_h(self) -> int:
        return round(14 + 5 * self.k)

    @property
    def gap(self) -> int:
        return round(2 + self.k)

    @property
    def margin(self) -> int:
        return round(2 + self.k)


def wait_text(seconds: float) -> str:
    """``0:45``, ``12:07``, ``1:02:07``."""
    s = max(0, int(seconds))
    if s >= 3600:
        return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"
    return f"{s // 60}:{s % 60:02d}"


def wait_color(seconds: float, rule_s: float) -> tuple[int, int, int]:
    if rule_s and seconds >= rule_s:
        return WAIT_OVER
    if rule_s and seconds >= rule_s / 2:
        return WAIT_LONG
    return WAIT_CALM


# --- shapes -----------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _arcs() -> np.ndarray:
    """Unit quarter circles for the corners, clockwise from the top right one."""
    out = []
    for start in (-90.0, 0.0, 90.0, 180.0):
        angles = np.radians(np.linspace(start, start + 90.0, _ARC))
        out.append(np.stack([np.cos(angles), np.sin(angles)], axis=1))
    return np.stack(out)


def rounded_points(x1: float, y1: float, x2: float, y2: float, r: float) -> np.ndarray:
    """A rounded rectangle's outline, in OpenCV's fixed point (``SHIFT`` bits)."""
    r = max(0.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    centres = np.array([[x2 - r, y1 + r], [x2 - r, y2 - r], [x1 + r, y2 - r], [x1 + r, y1 + r]])
    points = (centres[:, None, :] + _arcs() * r).reshape(-1, 2)
    return np.round(points * _ONE).astype(np.int32)


def _blend(
    image: np.ndarray,
    bounds: Sequence[float],
    draw: Callable[[np.ndarray, int, int], None],
    alpha: float,
) -> None:
    """Draw on a copy of a region (``draw(layer, ox, oy)``) and blend it back at ``alpha``."""
    if alpha <= 0.0:
        return
    h, w = image.shape[:2]
    x1, y1 = max(0, math.floor(bounds[0])), max(0, math.floor(bounds[1]))
    x2, y2 = min(w, math.ceil(bounds[2])), min(h, math.ceil(bounds[3]))
    if x2 <= x1 or y2 <= y1:
        return
    roi = image[y1:y2, x1:x2]
    if alpha >= 1.0:
        draw(roi, x1, y1)
        return
    layer = roi.copy()
    draw(layer, x1, y1)
    cv2.addWeighted(layer, alpha, roi, 1.0 - alpha, 0.0, dst=roi)


def _moved(points: np.ndarray, ox: int, oy: int) -> np.ndarray:
    return points - np.array([ox * _ONE, oy * _ONE], np.int32)


def draw_box(
    image: np.ndarray,
    box: Sequence[float],
    color: tuple[int, int, int],
    *,
    look: Look,
    opacity: float = 1.0,
    tint: tuple[int, int, int] | None = None,
) -> None:
    """One person's rounded box, ``box`` in pixels: the dark edge, the tint, the line."""
    x1, y1, x2, y2 = box
    points = rounded_points(x1, y1, x2, y2, look.radius(x2 - x1))
    pad = look.edge + 2
    bounds = (x1 - pad, y1 - pad, x2 + pad, y2 + pad)

    def edge(layer, ox, oy):
        cv2.polylines(layer, [_moved(points, ox, oy)], True, EDGE, look.edge, cv2.LINE_AA, SHIFT)

    def fill(layer, ox, oy):
        cv2.fillPoly(layer, [_moved(points, ox, oy)], tint or color, cv2.LINE_AA, SHIFT)

    def line(layer, ox, oy):
        cv2.polylines(layer, [_moved(points, ox, oy)], True, color, look.stroke, cv2.LINE_AA, SHIFT)

    _blend(image, bounds, edge, EDGE_ALPHA * opacity)
    _blend(image, (x1, y1, x2, y2), fill, TINT_ALPHA * opacity)
    _blend(image, bounds, line, look.stroke_alpha * opacity)


# --- text -------------------------------------------------------------------------------------

_HAS_FONTFACE = hasattr(cv2, "FontFace")


@lru_cache(maxsize=2)
def _face():
    return cv2.FontFace("sans")


@lru_cache(maxsize=256)
def _text_width(value: str, size: int, weight: int) -> int:
    if _HAS_FONTFACE:
        try:
            _x, _y, w, _h = cv2.getTextSize((4096, 512), value, (0, 0), _face(), size, weight)
            return int(w)
        except cv2.error:
            pass
    (w, _h), _base = cv2.getTextSize(value, cv2.FONT_HERSHEY_DUPLEX, size / 30.0, 1)
    return int(w)


@lru_cache(maxsize=64)
def _cap_height(size: int, weight: int) -> int:
    if _HAS_FONTFACE:
        try:
            _x, y, _w, _h = cv2.getTextSize((4096, 512), "0", (0, 0), _face(), size, weight)
            return int(-y)
        except cv2.error:
            pass
    (_w, h), _base = cv2.getTextSize("0", cv2.FONT_HERSHEY_DUPLEX, size / 30.0, 1)
    return int(h)


def _put(
    image: np.ndarray, value: str, org: tuple[int, int], color, size: int, weight: int
) -> None:
    if _HAS_FONTFACE:
        try:
            cv2.putText(image, value, org, color, _face(), size, weight)
            return
        except cv2.error:
            pass
    cv2.putText(image, value, org, cv2.FONT_HERSHEY_DUPLEX, size / 30.0, color, 1, cv2.LINE_AA)


# --- pills ------------------------------------------------------------------------------------


@dataclass
class _Rect:
    x: float
    y: float
    w: float
    h: float

    def overlaps(self, other: _Rect, pad: float = 0.0) -> bool:
        return (
            self.x < other.x + other.w + pad
            and other.x < self.x + self.w + pad
            and self.y < other.y + other.h + pad
            and other.y < self.y + self.h + pad
        )


_COST = {"natural": 0.0, "inside": 6.0, "up": 2.0, "right": 4.0, "left": 4.0}
_STICKY = 8.0
_CLIMB = 4
_HOLD = 6.0


def _pill_parts(look: Look) -> tuple[float, float, float, float]:
    """A pill's left padding, its dot's radius, the gap after the dot and the right padding."""
    h = look.pill_h
    return h * 0.42, h * 0.16, h * 0.3, h * 0.45


def _pill_width(text: str, look: Look) -> int:
    template = "".join("0" if c.isdigit() else c for c in text)  # the same width every second
    left, dot, gap, right = _pill_parts(look)
    return round(left + 2 * dot + gap + _text_width(template, look.font, look.weight) + right)


def _place(
    items: list[tuple[int, _Rect, float, float]],
    frame: tuple[int, int],
    look: Look,
    memory: dict[int, str],
) -> list[tuple[int, _Rect, str]]:
    """Where the pills go (``items``: track, box, pill width, priority), so none covers another:
    a simpler lib/labels.ts (natural, up, inside, right, left; last frame's choice first)."""
    fw, fh = frame
    gap, margin = look.gap, look.margin
    placed: list[_Rect] = []
    out: list[tuple[int, _Rect, str]] = []

    def inside_frame(r: _Rect) -> bool:
        return (
            r.x >= margin - 0.01
            and r.y >= margin - 0.01
            and r.x + r.w <= fw - margin + 0.01
            and r.y + r.h <= fh - margin + 0.01
        )

    def hit(r: _Rect, pad: float = 0.0) -> _Rect | None:
        return next((o for o in placed if r.overlaps(o, pad)), None)

    for order, (track, box, width, _priority) in enumerate(
        sorted(items, key=lambda item: (-item[3], item[0]))
    ):
        h = look.pill_h
        nx = min(max(box.x + box.w / 2 - width / 2, margin), fw - width - margin)
        above = box.y - h - gap
        top = above if above >= margin else min(max(box.y + gap, margin), fh - h - margin)
        natural = _Rect(nx, top, width, h)
        before = memory.get(track)
        pad = _HOLD if before and before != "natural" else 0.0
        options: list[tuple[float, str, _Rect]] = []
        for strategy in ("natural", "up", "inside", "right", "left"):
            rect = _attempt(strategy, natural, box, hit, inside_frame, gap, pad)
            if rect is not None:
                moved = math.hypot(rect.x - natural.x, rect.y - natural.y) + _COST[strategy]
                options.append((moved, strategy, rect))
        if options:
            best = min(options, key=lambda option: option[0])
            kept = next((o for o in options if o[1] == before), None)
            chosen = kept if kept is not None and kept[0] <= best[0] + _STICKY else best
            placed.append(chosen[2])
            out.append((track, chosen[2], chosen[1]))
        elif order == 0:  # the longest wait always shows
            placed.append(natural)
            out.append((track, natural, "natural"))
    return out


def _attempt(strategy, natural: _Rect, box: _Rect, hit, inside_frame, gap, pad) -> _Rect | None:
    if strategy == "natural":
        return None if hit(natural, pad) else natural
    if strategy == "inside":
        rect = _Rect(natural.x, box.y + gap, natural.w, natural.h)
        if inside_frame(rect) and rect.y + rect.h <= box.y + box.h and not hit(rect):
            return rect
        return None
    rect = _Rect(natural.x, natural.y, natural.w, natural.h)
    for step in range(_CLIMB + 1):
        other = hit(rect, pad if step == 0 else 0.0)
        if other is None:
            return None if step == 0 else rect if inside_frame(rect) else None
        if strategy == "up":
            rect = _Rect(rect.x, other.y - rect.h - gap, rect.w, rect.h)
        elif strategy == "right":
            rect = _Rect(other.x + other.w + gap, rect.y, rect.w, rect.h)
        else:
            rect = _Rect(other.x - rect.w - gap, rect.y, rect.w, rect.h)
        if not inside_frame(rect):
            return None
    return None


def _draw_pill(
    image: np.ndarray,
    rect: _Rect,
    text: str,
    dot_color,
    text_color,
    look: Look,
    opacity: float,
) -> None:
    x, y, w, h = round(rect.x), round(rect.y), round(rect.w), round(rect.h)
    shape = rounded_points(x, y, x + w, y + h, h / 2)

    def back(layer, ox, oy):
        cv2.fillPoly(layer, [_moved(shape, ox, oy)], PILL, cv2.LINE_AA, SHIFT)

    _blend(image, (x - 1, y - 1, x + w + 2, y + h + 2), back, PILL_ALPHA * opacity)
    left, dot_r, gap, _right = _pill_parts(look)
    cx, cy = x + left + dot_r, y + h / 2

    def front(layer, ox, oy):
        centre = (round((cx - ox) * _ONE), round((cy - oy) * _ONE))
        cv2.circle(layer, centre, round(dot_r * _ONE), dot_color, -1, cv2.LINE_AA, SHIFT)
        baseline = round(y + h / 2 + _cap_height(look.font, look.weight) / 2) - oy
        start = round(cx + dot_r + gap) - ox
        _put(layer, text, (start, baseline), text_color, look.font, look.weight)

    _blend(image, (x, y, x + w, y + h), front, opacity)


def _draw_leader(image, rect: _Rect, box: _Rect, color, opacity: float) -> None:
    tx, ty = box.x + box.w / 2, box.y
    x1 = min(max(tx, rect.x + 4), rect.x + rect.w - 4)
    y1 = rect.y if ty < rect.y else rect.y + rect.h
    if math.hypot(tx - x1, ty - y1) < 4:
        return
    a = (round(x1 * _ONE), round(y1 * _ONE))
    b = (round(tx * _ONE), round(ty * _ONE))
    bounds = (min(x1, tx) - 4, min(y1, ty) - 4, max(x1, tx) + 5, max(y1, ty) + 5)

    def under(layer, ox, oy):
        o = (ox * _ONE, oy * _ONE)
        cv2.line(layer, _sub(a, o), _sub(b, o), PILL, 3, cv2.LINE_AA, SHIFT)

    def over(layer, ox, oy):
        o = (ox * _ONE, oy * _ONE)
        cv2.line(layer, _sub(a, o), _sub(b, o), (255, 255, 255), 1, cv2.LINE_AA, SHIFT)
        cv2.circle(layer, _sub(b, o), round(2.5 * _ONE), color, -1, cv2.LINE_AA, SHIFT)

    _blend(image, bounds, under, 0.6 * opacity)
    _blend(image, bounds, over, LEADER_ALPHA * opacity)


def _sub(p: tuple[int, int], o: tuple[int, int]) -> tuple[int, int]:
    return (p[0] - o[0], p[1] - o[1])


# --- people -----------------------------------------------------------------------------------


def draw_people(
    image: np.ndarray,
    people: Sequence,
    *,
    wait_rule_s: float,
    neutral: bool,
    memory: dict[int, str] | None = None,
) -> None:
    """Draw ``people`` (``motion.Shown``: normalized boxes, opacity, role, wait now) into
    ``image``, in place. ``neutral``: the camera has no pharmacist zone, so a person without a
    wait is drawn in the neutral blue. ``memory``: where each pill went last frame (kept by the
    caller per video, so pills don't flip between two places)."""
    h, w = image.shape[:2]
    look = Look(w)
    boxes: list[tuple[object, _Rect]] = []
    for p in sorted(people, key=lambda p: p.box[3]):  # nearer people (lower) on top
        x1, y1, x2, y2 = p.box[0] * w, p.box[1] * h, p.box[2] * w, p.box[3] * h
        if x2 - x1 < 2 or y2 - y1 < 2 or p.opacity <= 0.0:
            continue
        if p.role == "staff":
            color = STAFF
        elif p.wait_s is None and neutral:
            color = NEUTRAL
        else:
            color = CUSTOMER
        line = color
        if p.wait_s is not None and wait_rule_s and p.wait_s >= wait_rule_s:
            line = WAIT_OVER
        draw_box(image, (x1, y1, x2, y2), line, look=look, opacity=p.opacity, tint=color)
        boxes.append((p, _Rect(x1, y1, x2 - x1, y2 - y1)))

    waiting = [(p, box) for p, box in boxes if p.wait_s is not None]
    if not waiting:
        if memory is not None:
            memory.clear()
        return
    texts = {p.track: wait_text(p.wait_s) for p, _box in waiting}
    items = [
        (p.track, box, float(_pill_width(texts[p.track], look)), float(p.wait_s))
        for p, box in waiting
    ]
    placed = _place(items, (w, h), look, memory if memory is not None else {})
    by_track = {p.track: (p, box) for p, box in waiting}
    for track, rect, strategy in placed:
        p, box = by_track[track]
        tone = wait_color(p.wait_s, wait_rule_s)
        if strategy in ("up", "right", "left"):
            _draw_leader(image, rect, box, tone, p.opacity)
        _draw_pill(image, rect, texts[track], CUSTOMER, tone, look, p.opacity)
    if memory is not None:
        memory.clear()
        memory.update({track: strategy for track, _rect, strategy in placed})
