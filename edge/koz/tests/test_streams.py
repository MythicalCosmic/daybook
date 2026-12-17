"""Only the streams it needs (docs/KOZ.md §14.7): an NVR camera's stream stays open while it is
enabled, watched (frames or video), recorded or cut for a clip, closes 20 s after none of these,
opens at once when asked for; a closed camera keeps its size and its online state in the inventory
(from the NVR's own picture when its stream never opened); the status page shows its snapshot."""

from __future__ import annotations

import threading
import time

import cv2
import numpy as np

from koz_agent.agent import SNAPSHOT_EVERY_S, STREAM_IDLE_S, Agent, CameraConfig
from koz_agent.client import DaybookClient
from koz_agent.clock import FakeClock
from koz_agent.detectors import SimDetector
from koz_agent.devserver import FakeDaybook
from koz_agent.sources import NvrSource, make_sim_sources

from .conftest import T0

TOKEN = "koz_" + "s" * 40


def _channel(n: int, clock) -> NvrSource:
    return NvrSource(f"nvr:{n}", f"Kamera {n}", f"rtsp://127.0.0.1:9/ch{n}", n, clock=clock)


def _picture(source: NvrSource, w: int = 640, h: int = 360) -> None:
    source._publish(np.zeros((h, w, 3), np.uint8), source.clock.time())


def _jpeg(w: int, h: int) -> bytes:
    ok, buf = cv2.imencode(".jpg", np.full((h, w, 3), 128, np.uint8))
    assert ok
    return buf.tobytes()


def test_only_the_cameras_someone_needs_keep_their_stream():
    clock = FakeClock(T0)
    sources = [_channel(n, clock) for n in range(1, 6)]
    agent = Agent(clock=clock, sources=sources, detector_for=lambda _s: SimDetector())
    for source in sources:
        _picture(source)
    agent.cams["nvr:1"].cfg = CameraConfig(enabled=True)  # analysed
    agent.pending_clips[55] = {"key": "nvr:3", "start": T0, "end": T0 + 20, "received_at": T0}
    agent.video_asked["nvr:4"] = ("srt://relay.test", T0)  # watched as video
    assert agent.decoding == 0  # no thread was started in this test
    clock.advance(STREAM_IDLE_S - 1)
    agent.housekeeping(clock.time())
    assert not any(s.closed for s in sources)  # nothing closes before 20 s
    clock.advance(2)
    agent.housekeeping(clock.time())
    assert {s.key for s in sources if s.closed} == {"nvr:2", "nvr:5"}
    # someone watches nvr:2: it opens at once, with the next live/ answer
    agent.watch = {"nvr:2"}
    agent._after_live({}, clock.time())
    assert not sources[1].closed
    agent.watch = set()
    clock.advance(STREAM_IDLE_S - 1)
    agent.housekeeping(clock.time())
    assert not sources[1].closed
    clock.advance(1.5)
    agent.housekeeping(clock.time())
    assert sources[1].closed
    # a same-PC stream asks for nvr:5 (§12.2): open while it watches
    sid = agent.hub.subscribe(["nvr:5"], 8)
    assert not sources[4].closed
    agent.hub.unsubscribe(sid)
    sims = make_sim_sources("demo", 1, clock, threaded=False, start=T0)
    other = Agent(clock=clock, sources=sims, detector_for=lambda _s: SimDetector())
    clock.advance(3 * STREAM_IDLE_S)
    other.housekeeping(clock.time())
    assert not any(s.closed for s in sims) and other.decoding == 2  # not an NVR: left alone


def test_a_closed_camera_keeps_its_size_and_state_in_the_inventory():
    clock = FakeClock(T0)
    seen = _channel(1, clock)
    _picture(seen, 704, 576)
    seen.close()
    assert seen.closed and seen.latest() is None  # nothing stale is shown as live
    line = seen.describe()
    assert (line["w"], line["h"], line["online"]) == (704, 576, True)
    never = _channel(2, clock)  # closed before its stream ever gave a frame
    never.error = "cannot open the stream"
    never.close()
    assert never.describe()["w"] is None and never.describe()["online"] is False
    assert never.saw_picture(1920, 1080) is True  # the NVR's picture of it came
    line = never.describe()
    assert (line["w"], line["h"], line["online"]) == (1920, 1080, True)
    never.missed_picture()
    assert never.online is False and never.size == (1920, 1080)
    never.open()
    _picture(never, 640, 360)  # its own stream: the stream's size from now on
    assert never.size == (640, 360) and never.online


def test_a_camera_opened_again_keeps_its_state_until_its_first_frame():
    clock = FakeClock(T0)
    source = _channel(1, clock)
    _picture(source, 704, 576)
    source.close()
    assert source.online  # it worked when closed
    # Asked for again (a wall opened): opening takes a second or two, ~10 s when 19 open at once.
    source.open()
    clock.advance(9)
    assert source.latest() is None
    assert source.online and source.describe()["online"] is True  # its tile keeps its picture
    _picture(source)  # the first frame
    assert source.online and not source.reopening
    # A camera offline when it was closed stays offline while it opens again…
    gone = _channel(2, clock)
    gone.error = "cannot open the stream"
    gone.close()
    gone.open()
    assert gone.online is False
    # …and one whose stream doesn't open again is offline as soon as that is known.
    again = _channel(3, clock)
    _picture(again)
    again.close()
    again.open()
    again.error = "cannot open the stream"
    assert again.online is False


def test_streams_open_side_by_side_not_one_at_a_time():
    """OpenCV holds a process-wide lock around opening a stream unless told FFmpeg is thread-safe:
    20 closed cameras asked for at once by a wall opened one after another (8 s for the last on
    the fake NVR). The box tells it before any stream opens; a value set from outside stays."""
    import os
    import subprocess
    import sys

    assert os.environ.get("OPENCV_FFMPEG_IS_THREAD_SAFE") == "1"
    code = "import os, koz_agent; print(os.environ['OPENCV_FFMPEG_IS_THREAD_SAFE'])"
    env = {**os.environ, "OPENCV_FFMPEG_IS_THREAD_SAFE": "0"}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert out.stdout.strip() == "0"


def test_the_nvr_picture_tells_daybook_the_size_of_a_camera_never_opened():
    clock = FakeClock(T0)
    fake = FakeDaybook(clock)
    fake.tokens = {TOKEN}
    client = DaybookClient("https://daybook.test", TOKEN, clock=clock, transport=fake.transport())
    dead, alive = _channel(1, clock), _channel(2, clock)
    pictures = {1: _jpeg(704, 576), 2: _jpeg(704, 576)}
    asked = []

    def nvr_snapshot(cam):
        asked.append((cam.key, clock.time()))
        return pictures[cam.source.channel]

    agent = Agent(
        clock=clock,
        sources=[dead, alive],
        detector_for=lambda _s: SimDetector(),
        client=client,
        nvr_snapshot=nvr_snapshot,
    )
    while clock.time() < T0 + 120:
        clock.advance(0.5)
        if not alive.closed:
            _picture(alive, 640, 360)  # only nvr:2 ever streams
        agent.housekeeping(clock.time())
        agent.net_tick()
    assert dead.closed and alive.closed  # nobody needs either
    first = fake.cameras["nvr:1"]
    assert (first["w"], first["h"], first["online"]) == (704, 576, True)
    second = fake.cameras["nvr:2"]
    assert (second["w"], second["h"], second["online"]) == (640, 360, True)
    # their snapshots come from the NVR's own picture every 10 minutes
    while clock.time() < T0 + 120 + SNAPSHOT_EVERY_S + 5:
        clock.advance(1.0)
        agent.housekeeping(clock.time())
        agent.net_tick()
    times = [t for key, t in asked if key == "nvr:1"]
    assert len(times) == 2 and times[1] - times[0] >= SNAPSHOT_EVERY_S - 1
    assert agent.still_of("nvr:1")[:2] == b"\xff\xd8"  # the status page shows it
    assert agent.preview_jpeg("nvr:1") == agent.still_of("nvr:1")
    assert agent.status()["cameras"][0]["closed"] is True


class FakeCapture:
    """An RTSP stream that always has a frame."""

    opened = 0

    def __init__(self) -> None:
        FakeCapture.opened += 1
        self.released = False

    def isOpened(self) -> bool:
        return True

    def get(self, _prop) -> float:
        return 0.0

    def grab(self) -> bool:
        time.sleep(0.01)
        return not self.released

    def retrieve(self):
        return True, np.zeros((288, 352, 3), np.uint8)

    def release(self) -> None:
        self.released = True


class FakeChannel(NvrSource):
    def _open(self):
        return FakeCapture()


def test_a_closed_stream_reads_nothing_until_it_opens_again():
    FakeCapture.opened = 0
    source = FakeChannel("nvr:7", "Kassa", "rtsp://127.0.0.1:9/702", 7)
    source.start()
    try:
        deadline = time.monotonic() + 5
        while source.latest() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert source.decoding and source.latest() is not None
        source.close()
        time.sleep(0.2)
        seq = source._seq
        time.sleep(0.3)
        assert source._seq == seq and not source.decoding  # no frame while closed
        assert source.size == (352, 288) and source.online
        source.open()
        deadline = time.monotonic() + 5
        while source.latest() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert source.latest() is not None and source.decoding and FakeCapture.opened == 2
    finally:
        source.stop()
    assert not any(t.name == "source-nvr:7" for t in threading.enumerate())


def test_many_streams_open_at_the_same_moment(tmp_path):
    """With opening side by side switched on, this platform's OpenCV and FFmpeg (Windows' build
    too) open twelve captures at the same moment and read every one."""
    import subprocess
    import sys

    code = r"""
import sys, threading
import koz_agent  # sets OPENCV_FFMPEG_IS_THREAD_SAFE before OpenCV loads
import cv2, numpy as np
path = sys.argv[1]
writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 10, (160, 120))
for i in range(10):
    writer.write(np.full((120, 160, 3), i * 20, np.uint8))
writer.release()
start = threading.Barrier(12)
read = []
def one():
    start.wait()
    cap = cv2.VideoCapture(path, cv2.CAP_FFMPEG)
    read.append(cap.isOpened() and all(cap.read()[0] for _ in range(5)))
    cap.release()
threads = [threading.Thread(target=one) for _ in range(12)]
for t in threads:
    t.start()
for t in threads:
    t.join(60)
print(sum(read), len(read))
"""
    video = tmp_path / "shop.avi"
    out = subprocess.run(
        [sys.executable, "-c", code, str(video)], capture_output=True, text=True, timeout=180
    )
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.split() == ["12", "12"]
