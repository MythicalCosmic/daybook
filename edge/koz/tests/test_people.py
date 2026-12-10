"""People in a crowd: hidden for a while they keep their id and wait, faint boxes continue them,
someone hidden for a moment still counts, and staff are known by the uniform (§5.2)."""

import numpy as np
import pytest

from koz_agent.analysis import UNIFORM_MIN_LOOKS, CameraAnalyzer
from koz_agent.appearance import BACKDROP_READY, PALETTE, person_feature
from koz_agent.frames import Detection
from koz_agent.rules import UNIFORM_COLOURS, Rules
from koz_agent.tracker import Tracker, similarity
from koz_agent.zones import ZoneSet

W, H = 960, 540
FLOOR = (200, 200, 205)  # BGR, a light grey floor
WHITE = (245, 245, 245)
BEIGE = (140, 180, 210)  # tan, #d2b48c
DARK = (40, 35, 30)
NAVY = (90, 40, 20)
RED = (40, 40, 200)
QUEUE = [
    {"id": "q1", "kind": "queue", "points": [[0, 0.6], [1, 0.6], [1, 1], [0, 1]]},
    {"id": "s1", "kind": "staff", "points": [[0, 0.0], [1, 0.0], [1, 0.3], [0, 0.3]]},
]


def box(cx, foot_y, h=120, w=50):
    return (cx - w / 2, foot_y - h, cx + w / 2, foot_y)


def picture(people):
    """A frame: ``people`` are (box, top, bottom, vest or None) in BGR."""
    rng = np.random.default_rng(7)
    image = np.full((H, W, 3), FLOOR, np.int16) + rng.integers(-5, 6, (H, W, 3))
    image = np.clip(image, 0, 255).astype(np.uint8)
    for (x1, y1, x2, y2), top, bottom, vest in people:
        x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)
        bw, bh = x2 - x1, y2 - y1
        image[y1 : y1 + int(0.15 * bh), x1 + int(0.3 * bw) : x2 - int(0.3 * bw)] = (60, 70, 90)
        image[y1 + int(0.15 * bh) : y1 + int(0.6 * bh), x1:x2] = top
        if vest:
            image[
                y1 + int(0.18 * bh) : y1 + int(0.58 * bh), x1 + int(0.25 * bw) : x2 - int(0.25 * bw)
            ] = vest
        image[y1 + int(0.6 * bh) : y2, x1 + 4 : x2 - 4] = bottom
    return image


def step(analyzer, t, people, score=0.9):
    """One analysed frame with these people (as in ``picture``) found at ``score``."""
    image = picture(people)
    detections = [Detection(p[0], score) for p in people]
    return analyzer.process(detections, t, W, H, image)


def test_hidden_in_the_queue_for_seconds_keeps_the_id_and_the_wait():
    analyzer = CameraAnalyzer(ZoneSet.from_json(QUEUE))
    customer = (box(300, 450), DARK, NAVY, None)
    r = None
    for i in range(61):  # 30 s in the queue
        r = step(analyzer, i * 0.5, [customer])
    assert r.wait_s == 30 and r.people[0].track == 1
    for i in range(16):  # 8 s behind someone: not seen at all
        r = step(analyzer, 30.5 + i * 0.5, [])
    r = step(analyzer, 38.5, [(box(330, 455), DARK, NAVY, None)])
    assert [p.track for p in r.people] == [1]
    assert r.wait_s == 38 and r.people[0].age_s == pytest.approx(38.5)


def test_a_new_customer_in_the_same_spot_is_someone_else():
    analyzer = CameraAnalyzer(ZoneSet.from_json(QUEUE))
    for i in range(41):  # 20 s in the queue, then gone
        step(analyzer, i * 0.5, [(box(300, 450), DARK, NAVY, None)])
    for i in range(8):
        step(analyzer, 20.5 + i * 0.5, [])
    r = step(analyzer, 24.5, [(box(300, 450), RED, RED, None)])
    assert [p.track for p in r.people] == [2] and r.wait_s == 0


def test_without_the_picture_a_long_hidden_person_is_new():
    """No colours to compare: after ``recent_s`` only position is left, which is not enough."""
    analyzer = CameraAnalyzer(ZoneSet.from_json(QUEUE))
    for i in range(10):
        analyzer.process([Detection(box(300, 450), 0.9)], i * 0.5, W, H)
    r = analyzer.process([Detection(box(300, 450), 0.9)], 4.5 + 4.0, W, H)
    assert r.people[0].track == 2


def test_faint_boxes_continue_someone_but_never_start_anyone():
    tracker = Tracker()
    for i in range(3):
        tracker.update([Detection(box(400, 400), 0.8)], i * 0.5)
    tracks = tracker.update([Detection(box(404, 400), 0.2), Detection(box(800, 400), 0.25)], 1.5)
    assert [tr.id for tr in tracks] == [1] and len(tracker.tracks) == 1
    t = 1.5
    while t < 1.0 + 8.0:  # kept by faint boxes alone for up to faint_max_s
        t += 0.5
        tracks = tracker.update([Detection(box(404, 400), 0.2)], t)
    assert [tr.id for tr in tracks] == [1]
    tracks = tracker.update([Detection(box(404, 400), 0.2)], t + 0.5)
    assert tracks == []  # lost now: a faint box alone is not enough any more


def test_hidden_legs_keep_the_foot_and_the_queue():
    """The queue zone starts at y 324: the box loses its lower half behind someone in front."""
    analyzer = CameraAnalyzer(ZoneSet.from_json(QUEUE))
    r = None
    for i in range(21):
        r = step(analyzer, i * 0.5, [((275, 220, 325, 345), DARK, NAVY, None)])
    assert r.queue == 1
    for i in range(10):
        r = step(analyzer, 10.5 + i * 0.5, [((275, 222, 325, 282), DARK, NAVY, None)])
        assert r.queue == 1 and r.people[0].track == 1
    assert r.wait_s == 15 and r.people[0].foot[1] > 0.6


def test_someone_hidden_for_a_moment_still_counts():
    analyzer = CameraAnalyzer(ZoneSet.from_json(QUEUE))
    a, b = (box(200, 450), DARK, NAVY, None), (box(600, 450), RED, DARK, None)
    r = None
    for i in range(10):
        r = step(analyzer, i * 0.5, [a, b])
    assert r.queue == 2
    r = step(analyzer, 5.0, [a])
    r = step(analyzer, 6.0, [a])
    assert r.people_count == 1 and r.queue == 2 and len(r.held) == 1  # 1.5 s hidden
    r = step(analyzer, 8.0, [a])
    assert r.queue == 1 and r.held == []  # 3.5 s: not counted any more (still remembered)


def empty_scene(analyzer, frames=BACKDROP_READY + 1):
    """The box learns the empty scene first (the backdrop)."""
    for i in range(frames):
        step(analyzer, i * 0.5, [])
    return frames * 0.5


def test_staff_in_the_uniform_are_not_in_the_queue():
    analyzer = CameraAnalyzer(ZoneSet.from_json(QUEUE))
    analyzer.uniform = ("white", "beige")
    t = empty_scene(analyzer)
    vest = (box(200, 450), WHITE, DARK, BEIGE)  # a beige vest over a white coat
    coat = (box(330, 450), BEIGE, BEIGE, None)  # a customer in a long beige coat
    dark = (box(460, 450), DARK, NAVY, None)
    r = None
    for i in range(UNIFORM_MIN_LOOKS + 2):
        r = step(analyzer, t + i * 0.5, [vest, coat, dark])
    roles = {round(p.box[0] * W): (p.role, p.in_queue, p.uniform) for p in r.people}
    assert roles == {
        175: ("staff", False, True),
        305: ("customer", True, False),
        435: ("customer", True, False),
    }
    assert r.queue == 2 and r.staff == 1 and r.wait_s >= 2


LINE = {"id": "l1", "kind": "line", "points": [[0.6, 0.62], [0.6, 0.98]], "in": "right"}


def test_staff_in_the_uniform_crossing_the_entrance_are_not_visitors():
    analyzer = CameraAnalyzer(ZoneSet.from_json([LINE]))
    analyzer.uniform = ("white", "beige")
    t = empty_scene(analyzer)
    crossings, entered = [], 0
    r = None
    for i in range(UNIFORM_MIN_LOOKS):
        step(analyzer, t + i * 0.5, [(box(480, 450), WHITE, DARK, BEIGE)])
    t += UNIFORM_MIN_LOOKS * 0.5
    for i, cx in enumerate((500, 530, 560, 590, 620, 650)):
        r = step(analyzer, t + i * 0.5, [(box(cx, 450), WHITE, DARK, BEIGE)])
        crossings += r.crossings
        entered += r.entered + r.exited
    assert len(crossings) == 1 and crossings[0].staff and entered == 0
    assert r.exited == 0


def test_a_customer_walking_in_still_counts_as_a_visitor():
    analyzer = CameraAnalyzer(ZoneSet.from_json([LINE]))
    analyzer.uniform = ("white", "beige")
    t = empty_scene(analyzer)
    counted = 0
    for i, cx in enumerate((480, 520, 560, 600, 640, 680)):
        r = step(analyzer, t + i * 0.5, [(box(cx, 450), DARK, NAVY, None)])
        counted += r.entered + r.exited
    assert counted == 1


def test_a_white_coat_alone_is_the_uniform_too():
    analyzer = CameraAnalyzer(ZoneSet.from_json(QUEUE))
    analyzer.uniform = ("white", "beige")
    t = empty_scene(analyzer)
    r = None
    for i in range(UNIFORM_MIN_LOOKS):
        r = step(analyzer, t + i * 0.5, [(box(300, 450), WHITE, WHITE, None)])
    assert r.people[0].role == "staff" and r.queue == 0


def test_no_uniform_set_means_no_staff_by_clothes():
    analyzer = CameraAnalyzer(ZoneSet.from_json(QUEUE))
    t = empty_scene(analyzer)
    r = None
    for i in range(UNIFORM_MIN_LOOKS + 2):
        r = step(analyzer, t + i * 0.5, [(box(300, 450), WHITE, DARK, BEIGE)])
    assert r.people[0].role == "customer" and r.queue == 1


def test_before_the_scene_is_learnt_nobody_is_judged():
    analyzer = CameraAnalyzer(ZoneSet.from_json(QUEUE))
    analyzer.uniform = ("white", "")
    r = None
    for i in range(6):
        r = step(analyzer, i * 0.5, [(box(300, 450), WHITE, WHITE, None)])
    assert r.people[0].role == "customer"


def test_the_clothes_tell_people_apart():
    image = picture([(box(200, 450), DARK, NAVY, None), (box(500, 450), RED, DARK, None)])
    again = picture([(box(260, 440), DARK, NAVY, None)])
    a, b = person_feature(image, box(200, 450)), person_feature(image, box(500, 450))
    a2 = person_feature(again, box(260, 440))
    assert similarity(a, a2) > 0.9 > 0.5 > similarity(a, b)
    assert person_feature(image, (10, 10, 13, 15)) is None  # too small to tell


def test_uniform_rules():
    assert set(PALETTE) == set(UNIFORM_COLOURS)
    rules = Rules.from_dict({"staff_uniform": "white", "staff_uniform_extra": "beige"})
    assert (rules.staff_uniform, rules.staff_uniform_extra) == ("white", "beige")
    assert Rules.from_dict({"staff_uniform": "plaid"}).staff_uniform == ""
    assert Rules.from_dict({"staff_uniform_extra": "beige"}).staff_uniform_extra == ""
    same = Rules.from_dict({"staff_uniform": "green", "staff_uniform_extra": "green"})
    assert (same.staff_uniform, same.staff_uniform_extra) == ("green", "")
    assert Rules().staff_uniform == "" and Rules().to_dict()["staff_uniform_extra"] == ""
