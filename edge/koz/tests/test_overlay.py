"""The people's boxes drawn into live video (docs/KOZ.md §13.3): the dashboard's colours, a wait
pill only for a customer waiting in a queue zone (white, amber from half the rule, coral from it),
pills that never cover each other or leave the picture, sizes that follow the picture."""

import numpy as np
import pytest

from koz_agent.motion import Shown
from koz_agent.overlay import (
    CUSTOMER,
    NEUTRAL,
    STAFF,
    WAIT_LONG,
    WAIT_OVER,
    Look,
    _place,
    _Rect,
    draw_people,
    wait_color,
    wait_text,
)

GREY = 128


def canvas(w: int = 960, h: int = 540) -> np.ndarray:
    return np.full((h, w, 3), GREY, np.uint8)


def shown(track, box, *, role="customer", wait=None, opacity=1.0) -> Shown:
    return Shown(
        track=track, box=box, opacity=opacity, role=role, in_queue=wait is not None, wait_s=wait
    )


def near(pixel, color, tol: int = 10) -> bool:
    return all(abs(int(a) - int(b)) <= tol for a, b in zip(pixel, color, strict=True))


def left_edge(image, box) -> np.ndarray:
    """The pixel on the middle of a box's left line."""
    h, w = image.shape[:2]
    return image[round((box[1] + box[3]) / 2 * h), round(box[0] * w)]


CUSTOMER_BOX = (0.10, 0.30, 0.18, 0.80)
STAFF_BOX = (0.50, 0.25, 0.58, 0.75)


def test_boxes_in_the_dashboards_colours():
    image = canvas()
    people = [shown(1, CUSTOMER_BOX), shown(2, STAFF_BOX, role="staff")]
    draw_people(image, people, wait_rule_s=120, neutral=False)
    assert near(left_edge(image, CUSTOMER_BOX), CUSTOMER)
    assert near(left_edge(image, STAFF_BOX), STAFF)
    # a soft dark edge just outside the line, a faint tint inside
    y = round(0.55 * 540)
    assert image[y, round(0.10 * 960) - 3].max() < GREY - 20
    inside = image[y, round(0.14 * 960)]
    assert not near(inside, (GREY, GREY, GREY), 2) and near(inside, (GREY, GREY, GREY), 20)
    # on a camera without a pharmacist zone, nobody can be told apart: neutral blue
    plain = canvas()
    draw_people(plain, people, wait_rule_s=120, neutral=True)
    assert near(left_edge(plain, CUSTOMER_BOX), NEUTRAL)
    assert near(left_edge(plain, STAFF_BOX), STAFF)


def _pill_area(image, box, look: Look) -> np.ndarray:
    h, w = image.shape[:2]
    x1, y1, x2 = box[0] * w, box[1] * h, box[2] * w
    top = max(0, round(y1 - look.pill_h - look.gap - 1))
    return image[top : round(y1 - look.edge), max(0, round(x1 - 30)) : round(x2 + 30)]


def test_a_wait_pill_only_for_customers_waiting_in_a_queue():
    look = Look(960)
    for person, pill in (
        (shown(1, CUSTOMER_BOX, wait=45.4), True),
        (shown(1, CUSTOMER_BOX), False),  # outside a queue zone
        (shown(1, CUSTOMER_BOX, role="staff"), False),
    ):
        image = canvas()
        draw_people(image, [person], wait_rule_s=120, neutral=False)
        area = _pill_area(image, CUSTOMER_BOX, look)
        dark = (area.max(axis=2) < 70).mean()
        white = (area.min(axis=2) > 230).sum()
        if pill:
            assert dark > 0.25 and white > 10, (dark, white)
        else:
            assert (area == GREY).all()


def test_the_wait_turns_amber_from_half_the_rule_and_coral_from_it():
    assert wait_color(59, 120) == (255, 255, 255)
    assert wait_color(60, 120) == WAIT_LONG and wait_color(119, 120) == WAIT_LONG
    assert wait_color(120, 120) == WAIT_OVER
    look = Look(960)
    for wait, tone, line in ((75.0, WAIT_LONG, CUSTOMER), (130.0, WAIT_OVER, WAIT_OVER)):
        image = canvas()
        draw_people(image, [shown(1, CUSTOMER_BOX, wait=wait)], wait_rule_s=120, neutral=True)
        area = _pill_area(image, CUSTOMER_BOX, look).reshape(-1, 3)
        assert any(near(px, tone, 30) for px in area), tone  # the text in its tone
        assert near(left_edge(image, CUSTOMER_BOX), line)  # the box coral from the rule too


def test_wait_text():
    assert wait_text(0) == "0:00" and wait_text(45.9) == "0:45" and wait_text(727) == "12:07"
    assert wait_text(3727) == "1:02:07"


def test_sizes_follow_the_picture():
    hd, sd = Look(960), Look(480)
    assert hd.stroke == sd.stroke == 2 and sd.stroke_alpha < hd.stroke_alpha == 1.0
    assert hd.font > sd.font >= 10 and hd.pill_h > sd.pill_h
    image = canvas(480, 270)
    draw_people(image, [shown(1, CUSTOMER_BOX, wait=30)], wait_rule_s=120, neutral=False)
    pixel = left_edge(image, CUSTOMER_BOX)  # lighter at 480: between the line and the picture
    assert not near(pixel, CUSTOMER, 4) and near(pixel, CUSTOMER, 60)


def test_a_fading_box_is_drawn_lighter():
    image = canvas()
    draw_people(image, [shown(1, CUSTOMER_BOX, opacity=0.5)], wait_rule_s=120, neutral=False)
    pixel = left_edge(image, CUSTOMER_BOX).astype(int)
    full = np.array(CUSTOMER)
    assert np.all(np.abs(pixel - full) > 15) and not near(pixel, (GREY, GREY, GREY), 15)


def test_pills_stay_in_the_picture():
    look = Look(960)
    items = [
        (1, _Rect(10, 0, 70, 200), 60.0, 30.0),  # at the top: inside its box
        (2, _Rect(930, 300, 30, 200), 60.0, 20.0),  # at the right edge
        (3, _Rect(-20, 300, 40, 200), 60.0, 10.0),  # cut by the left edge
    ]
    for _track, rect, _strategy in _place(items, (960, 540), look, {}):
        assert rect.x >= 0 and rect.x + rect.w <= 960 and rect.y >= 0 and rect.y + rect.h <= 540
    [top] = [r for t, r, _s in _place(items, (960, 540), look, {}) if t == 1]
    assert top.y > 0  # inside the box's top, not above the picture


def test_pills_never_cover_each_other_and_the_longest_wait_stays_put():
    """A queue seen from behind: boxes overlapping by half, every pill readable."""
    look = Look(960)
    items = [
        (i, _Rect(200 + 22 * i, 160 + 12 * i, 60, 200), 64.0, 100.0 - 10 * i) for i in range(5)
    ]
    placed = _place(items, (960, 540), look, {})
    rects = {track: rect for track, rect, _s in placed}
    assert len(rects) == 5
    for a in rects:
        for b in rects:
            assert a == b or not rects[a].overlaps(rects[b]), (a, b)
    first = next(s for t, _r, s in placed if t == 0)
    assert first == "natural"
    memory = {t: s for t, _r, s in placed}
    again = _place(items, (960, 540), look, memory)
    assert [s for _t, _r, s in again] == [s for _t, _r, s in placed]  # stable from frame to frame


@pytest.mark.parametrize("width", [960, 480])
def test_drawing_is_cheap(width):
    """Eight people, three of them waiting, at 960 and 480 px (measured costs are in the commit
    message; this only guards against a slow path)."""
    import time

    image = canvas(width, width * 9 // 16)
    people = [
        shown(i, (0.05 + 0.11 * i, 0.3, 0.13 + 0.11 * i, 0.85), wait=30.0 * i if i < 3 else None)
        for i in range(8)
    ]
    draw_people(image, people, wait_rule_s=120, neutral=False)
    started = time.perf_counter()
    for _ in range(20):
        draw_people(image, people, wait_rule_s=120, neutral=False)
    assert (time.perf_counter() - started) / 20 < 0.02
