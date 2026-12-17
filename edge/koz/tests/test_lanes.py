"""The network lanes (docs/KOZ.md §14.8): control, pictures and bulk each take their own turn, so a
slow snapshot never holds up ``live/``; ``fast`` makes ``live/`` come every second (§5.5); an
``OfflineError`` pauses only its own lane; a picture older than 1 s gives way to the next; a video
push that takes long to stop never holds up the control lane."""

from __future__ import annotations

import itertools
import threading
import time

import httpx
import numpy as np

from koz_agent import agent as agent_module
from koz_agent.agent import FRAME_MAX_AGE_S, LIVE_EVERY_S, LIVE_WATCHED_S, Agent, CameraConfig
from koz_agent.analysis import FrameResult
from koz_agent.client import DaybookClient
from koz_agent.clock import FakeClock, SystemClock
from koz_agent.detectors import SimDetector
from koz_agent.devserver import FakeDaybook
from koz_agent.frames import Frame
from koz_agent.lanes import Stopper, pushes_in
from koz_agent.sources import Source
from koz_agent.video import STOP_AFTER_S

from .conftest import T0

TOKEN = "koz_" + "t" * 40
URL = "srt://relay.test:8890?streamid=publish:koz/3:box:TOKEN1&passphrase=secret0123"


class StillSource(Source):
    """A camera that always has a fresh grey picture."""

    def __init__(self, key: str, clock, kind: str = "rtsp") -> None:
        super().__init__(key, key, clock)
        self.kind = kind
        self._image = np.full((360, 640, 3), 90, np.uint8)

    def latest(self):
        self._publish(self._image, self.clock.time())
        return self._frame


class FastDaybook(FakeDaybook):
    """The fake Daybook, saying ``fast`` while ``fast_at(t)`` is true."""

    fast_at = staticmethod(lambda _t: False)

    def handle(self, method, path, headers, body):
        status, reply = super().handle(method, path, headers, body)
        if path.endswith("/live/") and isinstance(reply, dict):
            reply["fast"] = bool(self.fast_at(self.clock.time()))
        return status, reply


def _box(clock, transport, sources, **kwargs) -> Agent:
    client = DaybookClient("https://daybook.test", TOKEN, clock=clock, transport=transport)
    return Agent(
        clock=clock,
        sources=sources,
        detector_for=lambda _s: SimDetector(),
        client=client,
        **kwargs,
    )


def test_a_slow_snapshot_never_holds_up_live():
    """Real threads: the NVR takes 3 s for a picture and the upload 3 s more; live/ keeps coming
    every second meanwhile (one lane for all of it waited at least 6 s)."""
    clock = SystemClock()
    fake = FastDaybook(clock)
    fake.tokens = {TOKEN}
    fake.fast_at = lambda _t: True
    slow = {"snapshots": []}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/snapshot/"):
            started = time.monotonic()
            time.sleep(3.0)  # outside the fake's lock: only this request waits
            slow["snapshots"].append(time.monotonic() - started)
        status, reply = fake.handle(
            request.method, request.url.path, dict(request.headers), request.read()
        )
        return httpx.Response(status) if reply is None else httpx.Response(status, json=reply)

    def nvr_picture(_cam):
        time.sleep(3.0)
        return None  # the picture failed: the stream's own is sent instead

    box = _box(
        clock,
        httpx.MockTransport(handler),
        [StillSource("nvr:1", clock, kind="nvr"), StillSource("nvr:2", clock, kind="nvr")],
        nvr_snapshot=nvr_picture,
    )
    box.start()
    try:
        time.sleep(8.0)
    finally:
        box.stop()
    lives = [entry["at"] for entry in fake.lives]
    gaps = [b - a for a, b in itertools.pairwise(lives)]
    assert slow["snapshots"], "no snapshot was uploaded"
    assert len(lives) >= 5 and max(gaps) < 2.5, gaps
    assert box.lanes["control"].state == "ok"


def _fast_box(fast_window):
    clock = FakeClock(T0)
    fake = FastDaybook(clock)
    fake.tokens = {TOKEN}
    fake.fast_at = lambda t: fast_window[0] <= t < fast_window[1]
    box = _box(clock, fake.transport(), [StillSource("rtsp:a", clock)])
    return clock, fake, box


def test_live_comes_every_second_while_the_live_page_is_open():
    window = (T0 + 30, T0 + 60)
    clock, fake, box = _fast_box(window)
    while clock.time() < T0 + 90:
        clock.advance(0.1)
        box.net_tick()
    times = [entry["at"] for entry in fake.lives]
    gaps = [(a, b - a) for a, b in itertools.pairwise(times)]
    fast = [gap for at, gap in gaps if window[0] + 1 <= at < window[1]]
    slow = [gap for at, gap in gaps if at >= window[1] + 1]
    assert len(fast) >= 25 and max(fast) <= LIVE_WATCHED_S + 0.15
    assert slow and min(slow) >= LIVE_EVERY_S - 0.15
    assert box.fast is False and box.status()["server"]["fast"] is False


def test_an_offline_lane_pauses_alone():
    """stats/ can't get through (say, a proxy refuses big bodies with a reset): the bulk lane
    pauses, while live/ keeps its rhythm on the control lane."""
    clock = FakeClock(T0)
    fake = FakeDaybook(clock, auto_setup=True)
    fake.tokens = {TOKEN}
    inner = fake.transport()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/stats/"):
            raise httpx.ConnectError("reset", request=request)
        return inner.handle_request(request)

    box = _box(clock, httpx.MockTransport(handler), [StillSource("rtsp:a", clock)])
    box.cams["rtsp:a"].cfg = CameraConfig(enabled=True)
    box.outbox = _MemoryOutbox()
    box.outbox.put_stats([{"key": "rtsp:a", "minute": "2026-11-23T13:00:00Z"}], created=T0)
    while clock.time() < T0 + 60:
        clock.advance(0.1)
        box.net_tick()
    assert box.lanes["bulk"].state == "offline" and box.lanes["control"].state == "ok"
    assert box.net_state == "ok"
    times = [entry["at"] for entry in fake.lives]
    assert max(b - a for a, b in itertools.pairwise(times)) <= LIVE_EVERY_S + 2.5
    assert box.outbox.count("stats") == 1  # kept for later


class _MemoryOutbox:
    def __init__(self) -> None:
        self.items: dict[int, tuple[str, dict, bytes | None]] = {}
        self._ids = itertools.count(1)

    def put_stats(self, rows, *, created):
        for row in rows:
            self.items[next(self._ids)] = ("stats", row, None)

    def put_event(self, event, image, *, created):
        self.items[next(self._ids)] = ("event", event, image)

    def peek(self, kind, limit):
        return [(i, b, blob) for i, (k, b, blob) in sorted(self.items.items()) if k == kind][:limit]

    def delete(self, ids):
        for i in ids:
            self.items.pop(i, None)

    def count(self, kind=None):
        return sum(1 for k, _b, _blob in self.items.values() if kind in (None, k))

    def purge(self, _now):
        return 0


def test_a_picture_older_than_a_second_gives_way_to_the_next():
    clock = FakeClock(T0)
    fake = FakeDaybook(clock)
    fake.tokens = {TOKEN}
    box = _box(clock, fake.transport(), [StillSource("rtsp:a", clock)])
    box.cams["rtsp:a"].cfg = CameraConfig(enabled=True)
    box._inventory_sent = True
    fake.cameras["rtsp:a"] = {"id": 1, "key": "rtsp:a"}
    cam = box.cams["rtsp:a"]
    box.watch = {"rtsp:a"}
    image = np.full((360, 640, 3), 120, np.uint8)
    old = Frame(image=image, t=clock.time() - FRAME_MAX_AGE_S - 0.2, seq=7)
    cam.frame, cam.result = old, FrameResult(t=old.t, w=640, h=360)
    box.pictures_tick()
    assert fake.frames == []  # 1.2 s old: not sent
    fresh = Frame(image=image, t=clock.time() - 0.3, seq=8)
    cam.frame, cam.result = fresh, FrameResult(t=fresh.t, w=640, h=360)
    box.pictures_tick()
    assert [f["key"] for f in fake.frames] == ["rtsp:a"]


class SlowStopPush:
    """A camera's video (one push, or a push per quality) whose stop takes 2 s: its ffmpeg hangs
    on a dead network."""

    made: list[SlowStopPush] = []

    def __init__(self, key, ffmpeg, encoder, picture, **_kw):
        self.key, self.url = key, ""
        self.stopped = threading.Event()
        SlowStopPush.made.append(self)

    def start(self):
        pass

    def ask(self, urls):
        pass

    def stop(self, wait=False):
        time.sleep(2.0)
        self.stopped.set()

    def status(self):
        return {"fps": 0.0, "error": None}

    def states(self):
        return {}


def test_a_video_that_stops_slowly_never_holds_up_the_control_lane(monkeypatch):
    SlowStopPush.made = []
    for name in ("VideoPush", "CameraVideo"):  # what the agent makes a camera's video with
        if hasattr(agent_module, name):
            monkeypatch.setattr(agent_module, name, SlowStopPush)
    clock = FakeClock(T0)
    fake = FakeDaybook(clock)
    fake.tokens = {TOKEN}
    window = (T0 + 5, T0 + 10)
    fake.video = lambda t: {"rtsp:a": URL} if window[0] <= t < window[1] else {}
    box = _box(
        clock, fake.transport(), [StillSource("rtsp:a", clock)], ffmpeg="ffmpeg", video_encoder="x"
    )
    box._stopper = Stopper()  # as in a real run (Agent.start)
    longest = 0.0
    while clock.time() < window[1] + STOP_AFTER_S + 3:
        clock.advance(0.25)
        started = time.monotonic()
        box.control_tick()
        longest = max(longest, time.monotonic() - started)
    [push] = SlowStopPush.made
    assert box.video == {} and longest < 1.0  # the stop went to a thread of its own
    assert push.stopped.wait(5.0)
    box._stopper.join(5.0)
    assert pushes_in({"a": push, "b": {"hd": push, "sd": object()}}) == [push, push]


def test_an_adopted_stop_passes_its_arguments_and_waits_when_asked():
    calls = []

    class Video:
        key = "nvr:3"

        def stop(self, wait=False):
            calls.append((threading.current_thread().name, wait))

    class Slotted:
        __slots__ = ("key",)

        def stop(self):
            calls.append("slotted")

    stopper, video, slotted = Stopper(), Video(), Slotted()
    stopper.adopt(video)
    stopper.adopt(slotted)  # can't be adopted: keeps its own stop
    video.stop(wait=True)
    assert calls == [(threading.current_thread().name, True)]  # here, at once
    video.stop()
    stopper.join(5)
    assert calls[1][0].startswith("koz-stop-") and calls[1][1] is False
    slotted.stop()
    assert calls[-1] == "slotted"
