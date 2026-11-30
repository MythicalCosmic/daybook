"""A tracker with stable ids for 1–2 analysed frames a second and people who hide behind each
other (a queue, a crowd at the counter).

Each frame:

1. **Confident detections** (``score >= high``) are matched to the tracks' predicted boxes, first
   by overlap (IoU) and then, for what is left, by the distance between centres measured in box
   heights, so people who walk far between two analysed frames keep their id. Clothes that look
   different (``features``, see :mod:`koz_agent.appearance`) veto a centre match.
2. **Faint detections** (``low <= score < high``: someone half hidden) only continue a track that
   was seen a moment ago and has no match yet, by a stricter overlap (ByteTrack's second
   association), for at most ``faint_max_s`` after its last confident match. They never start a
   track.
3. **Lost tracks** take a confident detection that comes back near where they went and looks like
   them, so a person hidden for seconds keeps their id, their age and their wait. Only steps 1–2
   match tracks seen in the last ``recent_s``: an older one needs the clothes to agree, or a new
   customer stepping into the same spot would take over someone else's wait.
4. The confident detections left start new tracks. A track not seen for ``max_age_s`` is dropped
   (``queue_age_s`` when it was last in a queue zone: people stand still there, behind others). Ids
   only grow.

A box that suddenly loses its lower part while its top stays put is someone whose legs are hidden
(``occluded``): ``foot_box`` then keeps their usual height, so their foot, and with it their zone,
does not jump.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .frames import Detection
from .geometry import Box, Point, centre, iou

OCCLUDED_BELOW = 0.72  # a box shorter than this share of the usual height, top in place
EDGE_PX = 2.0  # a box this close to the top or bottom of the picture is cut by the frame


def similarity(a: np.ndarray | None, b: np.ndarray | None) -> float | None:
    """How alike two appearance features are, 0..1 (Bhattacharyya over the two body halves)."""
    if a is None or b is None:
        return None
    return float(np.sqrt(a * b).sum() / 2.0)


@dataclass
class Track:
    id: int
    box: Box  # pixels, x1 y1 x2 y2, as detected
    score: float
    first_seen: float
    last_seen: float
    hits: int = 1
    prev_seen: float = 0.0  # last_seen before the frame that matched it last
    vx: float = 0.0  # centre velocity, pixels per second
    vy: float = 0.0
    visible: bool = True
    last_high: float = 0.0  # last match with a confident detection
    feature: np.ndarray | None = None  # the clothes' colours, averaged (confident matches only)
    height: float = 0.0  # usual full height, pixels (0: not known yet)
    occluded: bool = False  # the lower part of the person is hidden behind something
    # state kept by the analysis
    queue_since: float | None = None
    queue_last_in: float | None = None
    line_side: dict[str, int] = field(default_factory=dict)
    line_anchor: dict[str, Point] = field(default_factory=dict)
    uniform: list[float] = field(default_factory=list)  # recent uniform scores (analysis)
    staff_by_uniform: bool = False
    last_person: Any = None  # the analysis' Person of the last frame it was seen in

    def __post_init__(self) -> None:
        if not self.last_high:
            self.last_high = self.last_seen
        if not self.prev_seen:
            self.prev_seen = self.last_seen

    @property
    def box_height(self) -> float:
        return max(1.0, self.box[3] - self.box[1])

    def predicted_box(self, t: float, cap_s: float = 1.0) -> Box:
        dt = min(max(t - self.last_seen, 0.0), cap_s)
        dx, dy = self.vx * dt, self.vy * dt
        x1, y1, x2, y2 = self.box
        return (x1 + dx, y1 + dy, x2 + dx, y2 + dy)

    @property
    def foot_box(self) -> Box:
        """The box with the person's usual height when their lower part is hidden."""
        x1, y1, x2, y2 = self.box
        if self.occluded and self.height > y2 - y1:
            return (x1, y1, x2, y1 + self.height)
        return self.box


class Tracker:
    def __init__(
        self,
        *,
        iou_match: float = 0.2,
        max_jump: float = 1.2,
        max_age_s: float = 6.0,
        queue_age_s: float = 20.0,
        max_speed: float = 900.0,
        high: float = 0.35,
        low: float = 0.15,
        faint_iou: float = 0.4,
        faint_recent_s: float = 2.5,
        faint_max_s: float = 8.0,
        recent_s: float = 2.5,
        min_similarity: float = 0.35,
        relink_similarity: float = 0.6,
    ) -> None:
        self.iou_match = iou_match
        self.max_jump = max_jump  # in box heights
        self.max_age_s = max_age_s
        self.queue_age_s = queue_age_s
        self.max_speed = max_speed  # pixels per second
        self.high = high
        self.low = low
        self.faint_iou = faint_iou
        self.faint_recent_s = faint_recent_s
        self.faint_max_s = faint_max_s
        self.recent_s = recent_s
        self.min_similarity = min_similarity  # below it, a centre match is a different person
        self.relink_similarity = relink_similarity  # a lost track needs at least this
        self.tracks: dict[int, Track] = {}
        self._next_id = 1

    def reset(self) -> None:
        self.tracks.clear()

    def _keep_s(self, tr: Track) -> float:
        if tr.queue_last_in is not None and tr.queue_last_in >= tr.last_seen - 1.0:
            return self.queue_age_s
        return self.max_age_s

    def held(self, t: float, hold_s: float) -> list[Track]:
        """Tracks not seen this frame, but for less than ``hold_s``: most likely still there."""
        return [
            tr for tr in self.tracks.values() if not tr.visible and 0 < t - tr.last_seen <= hold_s
        ]

    def update(
        self,
        detections: list[Detection],
        t: float,
        features: list[np.ndarray | None] | None = None,
        frame_h: float | None = None,
    ) -> list[Track]:
        """Match one frame's detections (confident and faint, see the module) and return the
        tracks seen in it. ``features[i]`` belongs to ``detections[i]`` (None: not measured)."""
        for stale in [tr for tr in self.tracks.values() if t - tr.last_seen > self._keep_s(tr)]:
            del self.tracks[stale.id]
        feats = features if features is not None else [None] * len(detections)
        confident = [i for i, d in enumerate(detections) if d.score >= self.high]
        weak = [i for i, d in enumerate(detections) if self.low <= d.score < self.high]
        tracks = list(self.tracks.values())
        predicted = [tr.predicted_box(t) for tr in tracks]
        recent = [t - tr.last_seen <= self.recent_s for tr in tracks]
        assigned: dict[int, int] = {}  # track index → detection index
        used: set[int] = set()

        def take(pairs) -> None:
            for _cost, ti, di in sorted(pairs, key=lambda p: (p[0], p[1], p[2])):
                if ti not in assigned and di not in used:
                    assigned[ti] = di
                    used.add(di)

        # 1. confident detections by overlap
        take(
            (-overlap, ti, di)
            for ti, pbox in enumerate(predicted)
            if recent[ti]
            for di in confident
            if (overlap := iou(pbox, detections[di].box)) >= self.iou_match
        )
        # 1b. what is left by the distance between centres, unless the clothes differ
        pairs = []
        for ti, pbox in enumerate(predicted):
            if ti in assigned or not recent[ti]:
                continue
            ph = max(1.0, pbox[3] - pbox[1])
            for di in confident:
                if di in used:
                    continue
                distance = _distance(pbox, detections[di].box, ph)
                if distance is None or distance > self.max_jump:
                    continue
                alike = similarity(tracks[ti].feature, feats[di])
                if alike is not None and alike < self.min_similarity:
                    continue
                pairs.append((distance + (0.0 if alike is None else 0.5 * (1.0 - alike)), ti, di))
        take(pairs)
        # 2. faint detections continue tracks seen a moment ago, by a stricter overlap
        take(
            (-overlap, ti, di)
            for ti, pbox in enumerate(predicted)
            if ti not in assigned
            and t - tracks[ti].last_seen <= self.faint_recent_s
            and t - tracks[ti].last_high <= self.faint_max_s
            for di in weak
            if (overlap := iou(pbox, detections[di].box)) >= self.faint_iou
        )
        # 3. lost tracks take a confident detection near where they went that looks like them
        pairs = []
        for ti, tr in enumerate(tracks):
            if ti in assigned or tr.feature is None:
                continue
            gap = t - tr.last_seen
            last = tr.predicted_box(t, cap_s=0.5)
            ph = max(1.0, tr.height or tr.box_height)
            reach = self.max_jump + 0.4 * min(gap, 5.0)
            for di in confident:
                if di in used or feats[di] is None:
                    continue
                distance = _distance(last, detections[di].box, ph, ratio=(0.6, 1.7))
                if distance is None or distance > reach:
                    continue
                alike = similarity(tr.feature, feats[di])
                if alike is None or alike < self.relink_similarity:
                    continue
                pairs.append((distance / reach + (1.0 - alike), ti, di))
        take(pairs)

        for ti, tr in enumerate(tracks):
            di = assigned.get(ti)
            if di is None:
                tr.visible = False
                tr.occluded = False
                continue
            self._advance(tr, detections[di], feats[di], t, frame_h)

        for di in confident:
            if di in used:
                continue
            det = detections[di]
            tr = Track(id=self._next_id, box=det.box, score=det.score, first_seen=t, last_seen=t)
            tr.feature = feats[di]
            if not _cut(det.box, frame_h):
                tr.height = det.box[3] - det.box[1]
            self._next_id += 1
            self.tracks[tr.id] = tr

        return sorted((tr for tr in self.tracks.values() if tr.visible), key=lambda tr: tr.id)

    def _advance(
        self, tr: Track, det: Detection, feature: np.ndarray | None, t: float, frame_h: float | None
    ) -> None:
        dt = t - tr.last_seen
        if dt > 1e-6:
            old_c, new_c = centre(tr.box), centre(det.box)
            vx = (new_c[0] - old_c[0]) / dt
            vy = (new_c[1] - old_c[1]) / dt
            speed = (vx * vx + vy * vy) ** 0.5
            if speed > self.max_speed:
                vx, vy = vx * self.max_speed / speed, vy * self.max_speed / speed
            if dt > 2.0:  # back after a while: where it went says little about where it goes
                tr.vx, tr.vy = 0.0, 0.0
            elif tr.hits == 1:
                tr.vx, tr.vy = vx, vy
            else:
                tr.vx, tr.vy = 0.5 * tr.vx + 0.5 * vx, 0.5 * tr.vy + 0.5 * vy
        confident = det.score >= self.high
        height = det.box[3] - det.box[1]
        top_still = tr.height > 0 and abs(det.box[1] - tr.box[1]) <= 0.3 * tr.height
        tr.occluded = (
            tr.height > 0
            and height < OCCLUDED_BELOW * tr.height
            and top_still
            and not _cut(det.box, frame_h)
        )
        if confident and not tr.occluded and not _cut(det.box, frame_h):
            tr.height = height if tr.height <= 0 else 0.7 * tr.height + 0.3 * height
        if confident:
            tr.last_high = t
            if feature is not None and not tr.occluded:
                tr.feature = feature if tr.feature is None else 0.7 * tr.feature + 0.3 * feature
        tr.box = det.box
        tr.score = det.score
        tr.prev_seen = tr.last_seen
        tr.last_seen = t
        tr.hits += 1
        tr.visible = True


def _distance(
    pbox: Box, box: Box, ph: float, ratio: tuple[float, float] = (0.5, 2.0)
) -> float | None:
    """Centre distance in box heights, None when the sizes are too different to be one person."""
    dh = max(1.0, box[3] - box[1])
    if not ratio[0] <= dh / ph <= ratio[1]:
        return None
    pc, dc = centre(pbox), centre(box)
    return ((dc[0] - pc[0]) ** 2 + (dc[1] - pc[1]) ** 2) ** 0.5 / max(ph, dh)


def _cut(box: Box, frame_h: float | None) -> bool:
    """The box touches the top or the bottom of the picture: its height is not the person's."""
    if frame_h is None:
        return False
    return box[1] <= EDGE_PX or box[3] >= frame_h - EDGE_PX
