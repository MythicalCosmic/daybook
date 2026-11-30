"""Per-camera analysis of one frame: masks, tracking, zones, waits, line crossings and who is
staff (contract §4, §5.5, §5.6).

Staff are the people in a staff zone and, when the company names its uniform (§5.2
``staff_uniform``), the people wearing it, judged over several looks (:mod:`koz_agent.appearance`):
they are left out of the queue, count as staff for the unattended rule and do not count as visitors
when they cross an entrance line. Someone not seen for a moment (hidden behind another person) is
still counted for ``hold_s`` (``FrameResult.held``) and keeps their wait (:mod:`koz_agent.tracker`).
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field

import numpy as np

from .appearance import Backdrop, person_feature, uniform_score
from .frames import Detection
from .geometry import (
    Box,
    Point,
    clip_box,
    extend_segment,
    foot_point,
    segments_intersect,
    side_of_line,
    side_sign,
)
from .tracker import Track, Tracker
from .zones import ZoneSet

FOOT_MAX = 0.999999  # a box cut by the bottom edge still has its foot inside the frame
UNIFORM_LOOKS = 7  # the uniform is judged on a person's last looks…
UNIFORM_MIN_LOOKS = 3  # …once there are this many
UNIFORM_ON, UNIFORM_OFF = 0.55, 0.40  # their median: staff from ON, back to a customer below OFF


@dataclass(frozen=True)
class Person:
    track: int
    box: Box  # normalized x1 y1 x2 y2
    foot: Point  # normalized
    role: str  # "staff" inside a staff zone or in the uniform, otherwise "customer"
    zone: str | None
    in_queue: bool
    in_staff: bool
    wait_s: float | None  # only inside a queue zone
    score: float = 1.0
    vx: float = 0.0  # normalized units per second
    vy: float = 0.0
    age_s: float = 0.0  # since the track began on this camera
    uniform: bool = False  # staff by the uniform (outside a staff zone too)

    def to_meta(self, *, local: bool = False) -> dict:
        """The person in a live frame's meta: §5.6, plus ``age_s`` and ``score`` for the
        same-PC stream (§12.2)."""
        x1, y1, x2, y2 = self.box
        item: dict = {
            "track": self.track,
            "box": [round(x1, 4), round(y1, 4), round(x2 - x1, 4), round(y2 - y1, 4)],
            "role": self.role,
            "zone": self.zone,
        }
        if self.in_queue and self.wait_s is not None:
            item["wait_s"] = int(self.wait_s)
        if local:
            item["age_s"] = int(self.age_s)
            item["score"] = round(float(self.score), 2)
        return item


@dataclass(frozen=True)
class Crossing:
    track: int
    line: str
    direction: str  # "entered" or "exited"
    staff: bool = False  # someone in the uniform: not a visitor


@dataclass
class FrameResult:
    t: float
    w: int
    h: int
    people: list[Person] = field(default_factory=list)
    crossings: list[Crossing] = field(default_factory=list)
    held: list[Person] = field(default_factory=list)  # not seen in this frame, most likely there

    @property
    def people_count(self) -> int:
        return len(self.people)

    @property
    def queue(self) -> int:
        return sum(1 for p in (*self.people, *self.held) if p.in_queue)

    @property
    def staff(self) -> int:
        return sum(1 for p in (*self.people, *self.held) if p.in_staff)

    @property
    def wait_s(self) -> int:
        waits = [
            p.wait_s for p in (*self.people, *self.held) if p.in_queue and p.wait_s is not None
        ]
        return int(max(waits)) if waits else 0

    @property
    def entered(self) -> int:
        return sum(1 for c in self.crossings if c.direction == "entered" and not c.staff)

    @property
    def exited(self) -> int:
        return sum(1 for c in self.crossings if c.direction == "exited" and not c.staff)


class CameraAnalyzer:
    def __init__(
        self,
        zones: ZoneSet | None = None,
        *,
        queue_grace_s: float = 8.0,
        line_margin: float = 0.01,
        max_age_s: float = 6.0,
        hold_s: float = 2.5,
    ) -> None:
        self.zones = zones or ZoneSet()
        self.queue_grace_s = queue_grace_s
        self.line_margin = line_margin
        self.hold_s = hold_s
        self.tracker = Tracker(max_age_s=max_age_s)
        self.uniform: tuple[str, str] = ("", "")  # (main, extra) colours; "" main: off
        self.backdrop = Backdrop()

    def set_zones(self, zones: ZoneSet) -> None:
        old_lines = {z.id: z for z in self.zones.lines}
        self.zones = zones
        for zone in zones.lines:
            if old_lines.get(zone.id) != zone:
                for tr in self.tracker.tracks.values():
                    tr.line_side.pop(zone.id, None)
                    tr.line_anchor.pop(zone.id, None)

    def process(
        self,
        detections: list[Detection],
        t: float,
        w: int,
        h: int,
        image: np.ndarray | None = None,
    ) -> FrameResult:
        """``image``: the analysed picture, for the clothes' colours (the tracker's features, the
        uniform); without it people are told apart by position only."""
        kept: list[Detection] = []
        for det in detections:
            box = clip_box(det.box, w, h)
            if box[2] - box[0] < 2 or box[3] - box[1] < 2:
                continue
            if self.zones.in_mask(self._foot(box, w, h)):
                continue
            kept.append(Detection(box, det.score))

        features = None
        if image is not None:
            features = [
                person_feature(image, d.box) if d.score >= self.tracker.high else None for d in kept
            ]
        tracks = self.tracker.update(kept, t, features, frame_h=h)
        if image is not None and self.uniform[0]:
            self.backdrop.update(image, [d.box for d in kept])

        result = FrameResult(t=t, w=w, h=h)
        for tr in tracks:
            foot = self._foot(tr.foot_box, w, h)
            uniformed = self._uniform_step(tr, image)
            queue_zone = None if uniformed else self.zones.queue_zone(foot)
            staff_zone = self.zones.staff_zone(foot)
            in_staff = staff_zone is not None or uniformed

            wait = None
            if queue_zone is not None:
                # away from the queue only counts when seen elsewhere: someone hidden behind
                # others where they stood was in the queue all along
                hidden_there = tr.queue_last_in is not None and tr.queue_last_in >= tr.prev_seen
                gone_too_long = (
                    tr.queue_last_in is not None
                    and not hidden_there
                    and t - tr.queue_last_in > self.queue_grace_s
                )
                if tr.queue_since is None or gone_too_long:
                    tr.queue_since = t
                tr.queue_last_in = t
                wait = max(0.0, t - tr.queue_since)
            elif tr.queue_last_in is not None and t - tr.queue_last_in > self.queue_grace_s:
                tr.queue_since = None
                tr.queue_last_in = None

            for line in self.zones.lines:
                crossing = self._line_step(tr, line.id, line.points, line.inside or "left", foot)
                if crossing:
                    result.crossings.append(Crossing(tr.id, line.id, crossing, staff=uniformed))

            person = self._person(tr, foot, t, w, h, queue_zone is not None, in_staff, wait)
            tr.last_person = person
            result.people.append(person)

        for tr in self.tracker.held(t, self.hold_s):
            last = tr.last_person
            if last is None or not (last.in_queue or last.in_staff):
                continue
            waiting = last.in_queue and tr.queue_since is not None
            wait = max(0.0, t - tr.queue_since) if waiting else None
            result.held.append(
                Person(
                    track=last.track,
                    box=last.box,
                    foot=last.foot,
                    role=last.role,
                    zone=last.zone,
                    in_queue=last.in_queue,
                    in_staff=last.in_staff,
                    wait_s=wait,
                    score=last.score,
                    age_s=max(0.0, t - tr.first_seen),
                    uniform=last.uniform,
                )
            )
        return result

    def _person(
        self,
        tr: Track,
        foot: Point,
        t: float,
        w: int,
        h: int,
        in_queue: bool,
        in_staff: bool,
        wait: float | None,
    ) -> Person:
        x1, y1, x2, y2 = tr.box
        return Person(
            track=tr.id,
            box=(x1 / w, y1 / h, x2 / w, y2 / h),
            foot=foot,
            role="staff" if in_staff else "customer",
            zone=self.zones.zone_of(foot),
            in_queue=in_queue,
            in_staff=in_staff,
            wait_s=wait,
            score=tr.score,
            vx=tr.vx / w,
            vy=tr.vy / h,
            age_s=max(0.0, t - tr.first_seen),
            uniform=tr.staff_by_uniform,
        )

    def _uniform_step(self, tr: Track, image: np.ndarray | None) -> bool:
        """Add this look to the person's uniform scores and decide (see the module)."""
        main, extra = self.uniform
        if not main:
            tr.uniform.clear()
            tr.staff_by_uniform = False
            return False
        if image is not None and tr.score >= self.tracker.high and not tr.occluded:
            score = uniform_score(image, tr.box, self.backdrop, main, extra)
            if score is not None:
                tr.uniform.append(score)
                del tr.uniform[:-UNIFORM_LOOKS]
        if len(tr.uniform) >= UNIFORM_MIN_LOOKS:
            middle = statistics.median(tr.uniform)
            tr.staff_by_uniform = middle >= (UNIFORM_OFF if tr.staff_by_uniform else UNIFORM_ON)
        if tr.staff_by_uniform:
            tr.queue_since = tr.queue_last_in = None
        return tr.staff_by_uniform

    def _line_step(self, tr, line_id: str, points, inside: str, foot: Point) -> str | None:
        a, b = points
        side = side_of_line(foot, a, b, self.line_margin)
        if side == 0:
            return None
        previous = tr.line_side.get(line_id)
        anchor = tr.line_anchor.get(line_id)
        tr.line_side[line_id] = side
        tr.line_anchor[line_id] = foot
        if previous is None or previous == side or anchor is None:
            return None
        ea, eb = extend_segment(a, b, self.line_margin * 2)
        if not segments_intersect(anchor, foot, ea, eb):
            return None  # went round the end of the line
        return "entered" if side == side_sign(inside) else "exited"

    @staticmethod
    def _foot(box: Box, w: int, h: int) -> Point:
        fx, fy = foot_point(box)
        return (min(max(fx / w, 0.0), FOOT_MAX), min(max(fy / h, 0.0), FOOT_MAX))
