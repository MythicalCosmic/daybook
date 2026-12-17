"""People's boxes followed between analyses (docs/KOZ.md §13.3): a box follows its person by
optical flow at the video's rate, snaps back onto the detector's box within 150 ms, and fades out
within a second once it can't be followed or the analysis hasn't seen it for 1.5 s."""

import time

import cv2
import numpy as np
import pytest

from koz_agent.analysis import FrameResult, Person
from koz_agent.motion import (
    EASE_S,
    FADE_S,
    Follower,
    flow_picture,
    follow_boxes,
)

W, H = 480, 270
RNG = np.random.default_rng(7)
BACKGROUND = cv2.GaussianBlur(RNG.integers(0, 255, (H, W), dtype=np.uint8), (0, 0), 1.2)
TEXTURE = cv2.GaussianBlur(RNG.integers(0, 255, (160, 80), dtype=np.uint8), (0, 0), 1.0)


def scene(x: float, y: float, w: int = 40, h: int = 80) -> np.ndarray:
    """The textured background with a textured "person" of ``w`` × ``h`` at ``x, y`` (cut by the
    picture's edges)."""
    image = BACKGROUND.copy()
    patch = cv2.resize(TEXTURE, (w, h), interpolation=cv2.INTER_AREA)
    shift = np.float32([[1, 0, x - int(x)], [0, 1, y - int(y)]])
    patch = cv2.warpAffine(patch, shift, (w, h), borderMode=cv2.BORDER_REFLECT)
    x0, y0 = int(x), int(y)
    ax, ay, bx, by = max(0, x0), max(0, y0), min(W, x0 + w), min(H, y0 + h)
    if bx > ax and by > ay:
        image[ay:by, ax:bx] = patch[ay - y0 : by - y0, ax - x0 : bx - x0]
    return image


def person(track: int, box_px, *, wait=None, role="customer", vx=0.0, vy=0.0) -> Person:
    x1, y1, x2, y2 = box_px
    return Person(
        track=track,
        box=(x1 / W, y1 / H, x2 / W, y2 / H),
        foot=((x1 + x2) / 2 / W, y2 / H),
        role=role,
        zone="q1" if wait is not None else None,
        in_queue=wait is not None,
        in_staff=role == "staff",
        wait_s=wait,
        vx=vx,
        vy=vy,
    )


def result(t: float, *people: Person) -> FrameResult:
    return FrameResult(t=t, w=W, h=H, people=list(people))


def px(shown) -> np.ndarray:
    return np.array(shown.box) * (W, H, W, H)


def test_a_box_follows_its_person_between_analyses():
    f = Follower()
    x, y = 60.0, 100.0
    f.step(scene(x, y), 0.0, 0.0)
    f.analysed(result(0.0, person(1, (x, y, x + 40, y + 80))), None, 0.0)
    for i in range(1, 16):  # a second at 15 a second, 3 px right and 1 px down each time
        x, y = x + 3.0, y + 1.0
        f.step(scene(x, y), i / 15, i / 15)
    [shown] = f.shown(1.0)
    assert np.abs(px(shown) - (x, y, x + 40, y + 80)).max() < 3.0, px(shown)
    assert shown.opacity == 1.0


def test_a_box_grows_with_a_person_coming_closer():
    f = Follower()
    box = (100.0, 60.0, 140.0, 140.0)
    f.step(scene(100, 60), 0.0, 0.0)
    f.analysed(result(0.0, person(1, box)), None, 0.0)
    w, h = 40, 80
    for i in range(1, 11):
        w, h = round(40 * (1 + 0.03 * i)), round(80 * (1 + 0.03 * i))
        f.step(scene(120 - w / 2, 100 - h / 2, w, h), i / 15, i / 15)
    [shown] = f.shown(10 / 15)
    got = px(shown)
    assert got[2] - got[0] == pytest.approx(w, abs=3) and got[3] - got[1] == pytest.approx(h, abs=5)
    assert (got[0] + got[2]) / 2 == pytest.approx(120, abs=2)


def test_an_analysis_of_an_older_picture_is_carried_to_the_current_one():
    """The analysis took time: its boxes are about a picture 4 frames back. The shown box goes
    to where the person is now, not where the detector saw them."""
    f = Follower()
    frames = [scene(60 + 4 * i, 100) for i in range(5)]
    for i, image in enumerate(frames):
        f.step(image, i / 15, i / 15)
    detected = person(3, (60, 100, 100, 180), vx=0.0)
    f.analysed(result(0.0, detected), frames[0], 4 / 15)
    [shown] = f.shown(4 / 15 + 0.01)
    assert px(shown)[0] == pytest.approx(76, abs=2.5)
    # without a picture to carry it, the person's velocity does (at most 0.6 s of it)
    g = Follower()
    g.step(frames[-1], 4 / 15, 4 / 15)
    moving = person(3, (60, 100, 100, 180), vx=60 / W)
    g.analysed(result(0.0, moving), np.zeros((10, 10), np.uint8), 4 / 15)
    assert px(g.shown(0.3)[0])[0] == pytest.approx(76, abs=0.5)


def test_a_box_eases_onto_the_detectors_within_150_ms():
    f = Follower()
    f.step(scene(60, 100), 0.0, 0.0)
    f.analysed(result(0.0, person(1, (60, 100, 100, 180))), None, 0.0)
    f.step(scene(60, 100), 0.5, 0.5)
    f.analysed(result(0.5, person(1, (72, 100, 112, 180))), None, 0.5)  # the detector says 12 px on
    start = px(f.shown(0.5)[0])[0]
    middle = px(f.shown(0.5 + EASE_S / 2)[0])[0]
    end = px(f.shown(0.5 + EASE_S)[0])[0]
    assert start == pytest.approx(60, abs=0.5) and 60 < middle < 72 and end == pytest.approx(72)
    assert middle > 66  # eased out: most of the way at half the time


def test_a_box_jumps_to_someone_far_away_instead_of_sliding_across():
    f = Follower()
    f.step(scene(60, 100), 0.0, 0.0)
    f.analysed(result(0.0, person(1, (60, 100, 100, 180))), None, 0.0)
    f.analysed(result(0.4, person(1, (300, 100, 340, 180))), None, 0.4)
    assert px(f.shown(0.41)[0])[0] == pytest.approx(300)


def test_a_box_the_analysis_no_longer_sees_fades_out():
    f = Follower()
    f.step(scene(60, 100), 0.0, 0.0)
    both = result(0.0, person(1, (60, 100, 100, 180)), person(2, (300, 90, 340, 170)))
    f.analysed(both, None, 0.1)
    opacity = {}
    for i in range(1, 31):  # analyses twice a second that see only the second one
        now = i / 10
        f.step(scene(60, 100), now, now)
        if i % 5 == 0:
            f.analysed(result(now - 0.1, person(2, (300, 90, 340, 170))), None, now)
        opacity[i] = {s.track: s.opacity for s in f.shown(now)}
    assert opacity[15][1] == 1.0  # still there at 1.5 s
    assert opacity[20][1] == pytest.approx(0.5, abs=0.01)  # fading from 1.5 s, over a second
    assert set(opacity[26]) == {2} and opacity[26][2] == 1.0  # gone after the fade
    # no newer analysis at all (a slow one) is no reason to fade
    g = Follower()
    g.step(scene(60, 100), 0.0, 0.0)
    g.analysed(result(0.0, person(1, (60, 100, 100, 180))), None, 0.0)
    assert g.shown(3.0)[0].opacity == 1.0


def test_a_box_the_flow_loses_fades_and_comes_back_when_seen_again():
    f = Follower()
    f.step(scene(60, 100), 0.0, 0.0)
    f.analysed(result(0.0, person(1, (60, 100, 100, 180))), None, 0.0)
    rng = np.random.default_rng(11)
    for i in range(1, 5):  # something else covers them: nothing comes back
        noise = cv2.GaussianBlur(rng.integers(0, 255, (H, W), dtype=np.uint8), (0, 0), 1.2)
        f.step(noise, i / 15, i / 15)
    faded = f.shown(4 / 15 + FADE_S / 2)[0]
    assert 0.0 < faded.opacity < 0.75
    f.analysed(result(0.5, person(1, (60, 100, 100, 180))), None, 4 / 15 + FADE_S / 2)
    back = f.shown(4 / 15 + FADE_S / 2 + 0.2)[0]
    assert back.opacity == 1.0  # seen again: back in


def test_a_box_that_leaves_the_picture_fades():
    f = Follower()
    f.step(scene(400, 100), 0.0, 0.0)
    f.analysed(result(0.0, person(1, (400, 100, 440, 180))), None, 0.0)
    for i in range(1, 15):  # they walk out on the right
        f.step(scene(400 + 6 * i, 100), i / 15, i / 15)
    [leaving] = f.shown(14 / 15)
    assert px(leaving)[0] > 470  # followed to the edge
    f.analysed(result(0.9, person(2, (60, 100, 100, 180))), None, 1.0)  # no longer seen
    assert {s.track for s in f.shown(1.0 + FADE_S)} == {2}  # faded at once, not 1.5 s later


def test_a_new_number_for_the_same_person_keeps_their_box():
    """The tracker numbered someone anew: one box, eased, not a second one beside the first."""
    f = Follower()
    f.step(scene(60, 100), 0.0, 0.0)
    f.analysed(result(0.0, person(1, (60, 100, 100, 180))), None, 0.0)
    f.analysed(result(0.5, person(9, (62, 100, 102, 180))), None, 0.5)
    [shown] = f.shown(0.5 + EASE_S)
    assert shown.track == 9 and shown.opacity == 1.0


def test_a_new_person_fades_in_and_the_wait_ticks_between_analyses():
    f = Follower()
    f.step(scene(60, 100), 10.0, 10.0)
    f.analysed(result(10.0, person(4, (60, 100, 100, 180), wait=42.4)), None, 10.2)
    first = f.shown(10.2)[0]
    assert first.opacity == 0.0 and f.shown(10.2 + 0.15)[0].opacity == 1.0
    assert f.shown(11.7)[0].wait_s == pytest.approx(44.1)  # 42.4 at 10.0, 1.7 s later
    staff = Follower()
    staff.step(scene(60, 100), 0.0, 0.0)
    staff.analysed(result(0.0, person(5, (60, 100, 100, 180), role="staff")), None, 0.0)
    assert staff.shown(1.0)[0].wait_s is None


def test_after_a_stall_the_boxes_start_again_from_nothing():
    """Pictures seconds apart (the camera stalled): nothing is followed across, nothing old is
    left to draw or blur where people were."""
    f = Follower()
    f.step(scene(60, 100), 0.0, 0.0)
    f.analysed(result(0.0, person(1, (60, 100, 100, 180))), None, 0.0)
    f.step(scene(300, 100), 5.0, 5.0)
    assert f.shown(5.0) == []
    f.analysed(result(5.0, person(2, (300, 100, 340, 180))), None, 5.0)
    assert [s.track for s in f.shown(5.2)] == [2]


def test_no_fresh_analysis_fades_every_box():
    f = Follower()
    f.step(scene(60, 100), 0.0, 0.0)
    f.analysed(result(0.0, person(1, (60, 100, 100, 180))), None, 0.0)
    f.fade_all(1.0)
    assert f.shown(1.0 + FADE_S + 0.01) == []


def test_the_flow_pictures_match_the_videos():
    image = np.zeros((1080, 1920, 3), np.uint8)
    assert flow_picture(image).shape == (270, 480)
    assert flow_picture(np.zeros((161, 321, 3), np.uint8)).shape == (160, 320)


def test_following_is_cheap():
    """Eight people followed on a 480 px picture: well under the frame's time. (The measured
    cost on a laptop is in the commit message; this only guards against a slow path.)"""
    rng = np.random.default_rng(5)
    a = cv2.GaussianBlur(rng.integers(0, 255, (H, W), dtype=np.uint8), (0, 0), 1.2)
    b = np.roll(a, 2, axis=1)
    boxes = [np.array([20 + 55 * i, 60, 60 + 55 * i, 200], np.float64) for i in range(8)]
    follow_boxes(a, b, boxes)
    started = time.perf_counter()
    for _ in range(20):
        moves = follow_boxes(a, b, boxes)
    each = (time.perf_counter() - started) / 20
    assert all(m.moved for m in moves)
    assert all(abs(m.box[0] - box[0] - 2) < 0.5 for m, box in zip(moves, boxes, strict=True))
    assert each < 0.02, f"{each * 1000:.1f} ms"
