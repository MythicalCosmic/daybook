"""People's boxes followed between two analyses, for the boxes drawn into live video (§13.3).

The analysis sees a camera 1–3 times a second; its video plays at 8 or 15 frames a second. In
between, each person's box follows them on the pictures the video is made of: a few corners inside
the middle of the box (``goodFeaturesToTrack``) are followed to the next picture by pyramidal
Lucas–Kanade optical flow and back again, a point that doesn't come back to where it started is
dropped, and the box moves by the median of the points' moves and grows or shrinks by the median
change of their distances (median flow, Kalal et al. 2010). The flow runs on grey pictures at most
480 px wide, which keeps it near a millisecond per camera.

An analysis is about a picture a little older than the one on screen (it takes time), so its boxes
are first carried forward to the current picture the same way, picture by picture through the last
second of them (small steps the flow follows well, where one jump of a few hundred milliseconds of
walking would not), then each shown box eases onto its detector box (matched by track id) within
150 ms instead of jumping. A box the flow can't follow, or one that newer analyses haven't seen for
1.5 s, fades out in 1 s (at once when it is at the picture's edge: they walked out); a new one
fades in.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np

from .analysis import FrameResult, Person

FLOW_WIDTH = 480  # the flow's pictures are at most this wide
EASE_S = 0.15  # a box moves onto its detector box within this
APPEAR_S = 0.15  # a new box fades in this fast
LOST_S = 1.5  # a box newer analyses haven't seen this long fades out…
FADE_S = 1.0  # …over this long
FAIL_FRAMES = 3  # pictures in a row the flow lost a box before it fades
CARRY_MAX_S = 0.6  # without flow, a detector box is carried along its velocity at most this long
HISTORY_S = 1.2  # the pictures kept to carry an analysis to the current one
COAST_S = 0.5  # a box with nothing to follow keeps its last speed this long (someone walking out)
CARRY_STEPS = 6  # an analysis is carried through at most this many of the pictures since
GAP_S = 2.0  # pictures further apart than this (the camera stalled): start again from nothing
STILL_PX = 1.0  # someone whose velocity moves them less than this (flow pixels) since isn't carried
MAX_POINTS = 24  # corners followed per box
MIN_POINTS = 4  # fewer that came back: no move from the flow
KEEP_SHARE = 0.4  # nor when fewer than this share of a box's corners came back…
SPREAD_MAX_PX = 2.5  # …or they moved apart (median distance from their median move): not a person
FB_MAX_PX = 1.0  # a point that comes back further than this from where it started is dropped
STEP_SCALE = 0.08  # a box grows or shrinks at most this much from one picture to the next
VISIBLE_MIN = 0.25  # a box with less of itself in the picture has left it
EDGE = 0.02  # a box this close to the picture's edge that the analysis no longer sees has left it
_WIN = (11, 11)  # small windows hold less of what is behind a person: closer and cheaper
_LEVELS = 2
_CRITERIA = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 10, 0.03)
_EDGE = 10.0  # no corners this close to the picture's edge


def flow_picture(image: np.ndarray) -> np.ndarray:
    """``image`` as the flow sees it: grey and at most ``FLOW_WIDTH`` wide, with even sides, so
    the same camera always gives the same size (``video.fit``)."""
    h, w = image.shape[:2]
    if w > FLOW_WIDTH:
        h, w = round(h * FLOW_WIDTH / w), FLOW_WIDTH
        image = cv2.resize(image, (w - w % 2, h - h % 2), interpolation=cv2.INTER_AREA)
    elif w % 2 or h % 2:
        image = image[: h - h % 2, : w - w % 2]
    if image.ndim == 3:
        image = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return image


@dataclass(frozen=True)
class Move:
    """A box followed from one picture to the next (pixels ``x1 y1 x2 y2``)."""

    box: np.ndarray  # where it is now (the same box when nothing could be followed)
    seeds: int  # corners found in it
    kept: int  # corners that went there and came back

    @property
    def moved(self) -> bool:
        return self.kept >= MIN_POINTS

    @property
    def failed(self) -> bool:
        """It had corners to follow, but they didn't agree: hidden, blurred or gone."""
        return self.seeds >= MIN_POINTS and not self.moved


def _seeds(gray: np.ndarray, box: np.ndarray) -> np.ndarray | None:
    """Corners in the middle of ``box`` (of its part in the picture), where the person is rather
    than what is behind them."""
    h, w = gray.shape[:2]
    x1, y1, x2, y2 = (float(v) for v in box)
    x1, y1, x2, y2 = max(0.0, x1), max(0.0, y1), min(float(w), x2), min(float(h), y2)
    bw, bh = x2 - x1, y2 - y1
    # the flow is unsure within a window of the edge (its pyramid reflects the picture there)
    x1, y1 = max(x1, _EDGE), max(y1, _EDGE)
    x2, y2 = min(x2, w - _EDGE), min(y2, h - _EDGE)
    ax, ay = int(x1 + bw * 0.2), int(y1 + bh * 0.08)
    bx, by = math.ceil(x2 - bw * 0.2), math.ceil(y2 - bh * 0.08)
    if bx - ax < 6 or by - ay < 6:
        return None
    spacing = max(2.0, min(bx - ax, by - ay) / 10)
    points = cv2.goodFeaturesToTrack(gray[ay:by, ax:bx], MAX_POINTS, 0.01, spacing, blockSize=3)
    if points is None:
        return None
    return points.reshape(-1, 2) + np.array([ax, ay], np.float32)


@lru_cache(maxsize=64)
def _pairs(n: int) -> tuple[np.ndarray, np.ndarray]:
    return np.triu_indices(n, 1)


def _scale(before: np.ndarray, after: np.ndarray) -> float:
    """The median change of the points' distances to each other, within ``STEP_SCALE``."""
    if len(before) < 5:
        return 1.0
    i, j = _pairs(len(before))
    d0 = np.linalg.norm(before[i] - before[j], axis=1)
    d1 = np.linalg.norm(after[i] - after[j], axis=1)
    keep = d0 > 4.0
    if np.count_nonzero(keep) < 5:
        return 1.0
    scale = float(np.median(d1[keep] / d0[keep]))
    return min(1.0 + STEP_SCALE, max(1.0 - STEP_SCALE, scale))


def follow_boxes(prev: np.ndarray, nxt: np.ndarray, boxes: list[np.ndarray]) -> list[Move]:
    """Every box (pixels of ``prev``) followed to ``nxt`` (both grey, the same size): one flow
    there and one back for all the boxes' corners together."""
    moves = [Move(np.asarray(box, np.float64), 0, 0) for box in boxes]
    seeds, spans = [], []
    count = 0
    for index, box in enumerate(boxes):
        points = _seeds(prev, box)
        if points is not None:
            seeds.append(points)
            spans.append((index, count, count + len(points)))
            count += len(points)
    if not seeds:
        return moves
    p0 = np.concatenate(seeds).reshape(-1, 1, 2)
    p1, st1, _err = cv2.calcOpticalFlowPyrLK(
        prev, nxt, p0, None, winSize=_WIN, maxLevel=_LEVELS, criteria=_CRITERIA
    )
    back, st2, _err = cv2.calcOpticalFlowPyrLK(
        nxt, prev, p1, None, winSize=_WIN, maxLevel=_LEVELS, criteria=_CRITERIA
    )
    a, b = p0.reshape(-1, 2), p1.reshape(-1, 2)
    there_and_back = np.linalg.norm(back.reshape(-1, 2) - a, axis=1)
    good = (st1.ravel() == 1) & (st2.ravel() == 1) & (there_and_back <= FB_MAX_PX)
    for index, start, end in spans:
        keep = good[start:end]
        kept = int(np.count_nonzero(keep))
        if kept < max(MIN_POINTS, KEEP_SHARE * (end - start)):
            moves[index] = Move(moves[index].box, end - start, 0)
            continue
        before, after = a[start:end][keep], b[start:end][keep]
        shifts = after - before
        dx, dy = np.median(shifts, axis=0)
        if np.median(np.linalg.norm(shifts - (dx, dy), axis=1)) > SPREAD_MAX_PX:
            moves[index] = Move(moves[index].box, end - start, 0)  # chance matches, not one move
            continue
        scale = _scale(before, after)
        x1, y1, x2, y2 = (float(v) for v in boxes[index])
        cx, cy = (x1 + x2) / 2 + float(dx), (y1 + y2) / 2 + float(dy)
        hw, hh = (x2 - x1) / 2 * scale, (y2 - y1) / 2 * scale
        moves[index] = Move(np.array([cx - hw, cy - hh, cx + hw, cy + hh]), end - start, kept)
    return moves


def _visible(box: np.ndarray) -> float:
    """How much of a normalized box is inside the picture (0..1)."""
    x1, y1, x2, y2 = (float(v) for v in box)
    area = max(1e-9, (x2 - x1) * (y2 - y1))
    w = max(0.0, min(1.0, x2) - max(0.0, x1))
    h = max(0.0, min(1.0, y2) - max(0.0, y1))
    return w * h / area


def _at_edge(box: np.ndarray) -> bool:
    return bool(box[0] <= EDGE or box[1] <= EDGE or box[2] >= 1.0 - EDGE or box[3] >= 1.0 - EDGE)


def _ease(k: float) -> float:
    return 1.0 - (1.0 - k) ** 3


@dataclass(frozen=True)
class Shown:
    """A person as one picture of the video shows them."""

    track: int
    box: tuple[float, float, float, float]  # normalized x1 y1 x2 y2, in this picture
    opacity: float  # 0..1 while fading in or out
    role: str
    in_queue: bool
    wait_s: float | None  # a customer's wait in a queue zone, now


class _Track:
    __slots__ = (
        "born_at",
        "box",
        "coast",
        "ease_at",
        "fade_at",
        "fails",
        "offset",
        "person",
        "seen_t",
        "velocity",
    )

    def __init__(self, person: Person, box: np.ndarray, seen_t: float, now: float) -> None:
        self.person = person
        self.box = box  # normalized, in the current picture
        self.seen_t = seen_t  # the analysed picture that last saw them
        self.offset = np.zeros(4)  # what is left to ease: shown = box + offset * (1 - ease)
        self.ease_at = now
        self.born_at = now
        self.fade_at: float | None = None
        self.fails = 0
        self.velocity = np.array([person.vx, person.vy])  # normalized a second, from the flow
        self.coast = 0.0  # seconds without anything to follow

    def follow(self, move: Move, size: np.ndarray, dt: float) -> None:
        """Move along with the flow, or coast on its speed for a moment when there is none."""
        if move.moved:
            box = move.box / size
            shift = (box[:2] + box[2:]) / 2 - (self.box[:2] + self.box[2:]) / 2
            self.velocity = 0.5 * self.velocity + 0.5 * shift / dt
            self.box, self.coast = box, 0.0
            return
        self.coast += dt
        if self.coast <= COAST_S:
            self.box = self.box + np.tile(self.velocity * dt, 2)

    def shown_box(self, now: float) -> np.ndarray:
        k = (now - self.ease_at) / EASE_S
        if k >= 1.0 or not self.offset.any():
            return self.box
        return self.box + self.offset * (1.0 - _ease(max(0.0, k)))

    def opacity(self, now: float) -> float:
        alpha = min(1.0, max(0.0, (now - self.born_at) / APPEAR_S))
        if self.fade_at is not None:
            alpha = min(alpha, max(0.0, 1.0 - (now - self.fade_at) / FADE_S))
        return alpha

    def fade(self, now: float) -> None:
        if self.fade_at is None:
            self.fade_at = now

    def snap(self, person: Person, target: np.ndarray, seen_t: float, now: float) -> None:
        shown = self.shown_box(now)
        offset = shown - target
        w, h = target[2] - target[0], target[3] - target[1]
        far = abs(offset[0] + offset[2]) / 2 > w or abs(offset[1] + offset[3]) / 2 > h / 2
        self.offset = np.zeros(4) if far else offset  # someone else's box: no slide across
        self.ease_at = now
        self.box = target
        self.person = person
        self.seen_t = seen_t
        self.fails = 0
        if self.fade_at is not None:  # back: fade in from where the fade got to
            alpha = self.opacity(now)
            self.fade_at = None
            self.born_at = now - alpha * APPEAR_S


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return float(inter / union) if union > 0 else 0.0


class Follower:
    """One camera's people between analyses (see the module). Not thread-safe: the video's
    scene calls it under its lock. Times are the agent's clock; boxes are normalized."""

    def __init__(self) -> None:
        self.tracks: dict[int, _Track] = {}
        self.gray: np.ndarray | None = None  # the current picture, as the flow sees it
        self.t = 0.0  # when it was taken
        self.history: deque[tuple[float, np.ndarray]] = deque()  # the last pictures, oldest first
        self.analysis_t = -math.inf  # the newest analysed picture applied…
        self.analysis_at = -math.inf  # …and when it came

    def step(self, gray: np.ndarray, t: float, now: float) -> None:
        """Follow every box from the previous picture to ``gray``, taken at ``t``."""
        prev, prev_t, self.gray, self.t = self.gray, self.t, gray, t
        if prev is not None and (prev.shape != gray.shape or t - prev_t > GAP_S):
            # nothing to follow across: the next analysis brings the people back
            self.history.clear()
            self.tracks.clear()
            prev = None
        self.history.append((t, gray))
        while t - self.history[0][0] > HISTORY_S:
            self.history.popleft()
        if prev is None or prev.shape != gray.shape or not self.tracks:
            return
        h, w = gray.shape[:2]
        size = np.array([w, h, w, h], np.float64)
        dt = max(1e-3, t - self.history[-2][0]) if len(self.history) > 1 else 1 / 15
        tracks = list(self.tracks.values())
        moves = follow_boxes(prev, gray, [tr.box * size for tr in tracks])
        for tr, move in zip(tracks, moves, strict=True):
            tr.follow(move, size, dt)
            tr.fails = tr.fails + 1 if move.failed else 0
            if tr.fails >= FAIL_FRAMES or _visible(tr.box) < VISIBLE_MIN:
                tr.fade(now)

    def analysed(self, result: FrameResult, then: np.ndarray | None, now: float) -> None:
        """Put the boxes on ``result``'s: its people carried from the analysed picture ``then``
        (grey; None when it is the current picture) to the current one, each eased in."""
        if result.t > self.analysis_t:
            self.analysis_t, self.analysis_at = result.t, now
        if self.gray is None:
            return
        h, w = self.gray.shape[:2]
        size = np.array([w, h, w, h], np.float64)
        people = list(result.people)
        detected = [np.array(p.box, np.float64) for p in people]
        gap = min(max(0.0, self.t - result.t), CARRY_MAX_S) if then is not None else 0.0
        # people standing still (most of a queue) stay where the detector saw them
        moving = [i for i, p in enumerate(people) if not self._still(p, gap, w, h)]
        carried: dict[int, np.ndarray] | None = None
        if then is not None and then.shape == self.gray.shape:
            boxes = self._carry(then, result.t, [detected[i] * size for i in moving])
            carried = {i: box / size for i, box in zip(moving, boxes, strict=True)}
        for index, person in enumerate(people):
            if carried is not None:
                target = carried.get(index, detected[index])
            elif then is not None:  # no pictures to carry it: along its velocity
                v = np.array([person.vx, person.vy, person.vx, person.vy])
                target = detected[index] + v * gap
            else:
                target = detected[index]
            tr = self.tracks.get(person.track)
            if tr is None:
                tr = self._renamed(target, {p.track for p in people})
                if tr is not None:  # the tracker gave someone a new number: keep their box
                    self.tracks.pop(tr.person.track, None)
                    self.tracks[person.track] = tr
            if tr is None:
                self.tracks[person.track] = _Track(person, target, result.t, now)
            else:
                tr.snap(person, target, result.t, now)
        if result.t >= self.analysis_t:
            seen = {p.track for p in people}
            for track, tr in self.tracks.items():
                if track not in seen and _at_edge(tr.box):
                    tr.fade(now)  # gone out of the picture, not hidden for a moment

    def _still(self, person: Person, gap: float, w: int, h: int) -> bool:
        """Known to stand still: an older track whose speed, the tracker's and the flow's, moves
        them less than ``STILL_PX`` over ``gap`` (a new one may be walking in)."""
        if person.age_s < 1.0:
            return False
        speeds = [math.hypot(person.vx * w, person.vy * h)]
        tr = self.tracks.get(person.track)
        if tr is not None:
            speeds.append(math.hypot(tr.velocity[0] * w, tr.velocity[1] * h))
        return max(speeds) * gap <= STILL_PX

    def _carry(self, then: np.ndarray, t: float, boxes: list[np.ndarray]) -> list[np.ndarray]:
        """``boxes`` (pixels of ``then``, the picture analysed at ``t``) carried to the current
        picture through the ones since, at most ``CARRY_STEPS`` of them evenly spread (a box the
        flow can't move stays where it was)."""
        if not boxes:
            return boxes
        since = [gray for taken, gray in self.history if taken > t]
        if len(since) > CARRY_STEPS:
            picks = np.linspace(0, len(since) - 1, CARRY_STEPS).round().astype(int)
            since = [since[i] for i in picks]
        prev = then
        for gray in since:
            boxes = [move.box for move in follow_boxes(prev, gray, boxes)]
            prev = gray
        return boxes

    def _renamed(self, target: np.ndarray, numbers: set[int]) -> _Track | None:
        """A box the analysis didn't name again that sits where a new number is: the same person."""
        best, best_iou = None, 0.5
        for track, tr in self.tracks.items():
            if track in numbers:
                continue
            iou = _iou(tr.box, target)
            if iou > best_iou:
                best, best_iou = tr, iou
        return best

    def fade_all(self, now: float) -> None:
        """No fresh analysis (the camera off, or its analysis stopped): every box fades out."""
        for tr in self.tracks.values():
            tr.fade(now)

    def shown(self, now: float) -> list[Shown]:
        """The people to draw (and blur) in the current picture, at ``now``."""
        out: list[Shown] = []
        for track, tr in list(self.tracks.items()):
            if tr.fade_at is None and self.analysis_t > tr.seen_t and now - tr.seen_t > LOST_S:
                # from 1.5 s after it was last seen, or from the analysis that told
                tr.fade_at = min(now, max(tr.seen_t + LOST_S, self.analysis_at))
            alpha = tr.opacity(now)
            if tr.fade_at is not None and alpha <= 0.0:
                del self.tracks[track]
                continue
            p = tr.person
            wait = None
            if p.role == "customer" and p.in_queue and p.wait_s is not None:
                wait = p.wait_s + max(0.0, now - tr.seen_t)
            box = tr.shown_box(now)
            out.append(
                Shown(
                    track=track,
                    box=(float(box[0]), float(box[1]), float(box[2]), float(box[3])),
                    opacity=alpha,
                    role=p.role,
                    in_queue=p.in_queue,
                    wait_s=wait,
                )
            )
        return out
