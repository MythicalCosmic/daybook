"""Live video to Daybook's relay (docs/KOZ.md §13.3): a push per camera and quality asked for
(``hd`` ≤ 960 px at 15/s, ``sd`` ≤ 480 px at 8/s), the latest picture masked, heads blurred and the
people's boxes drawn in, as H.264 over SRT, retried with backoff, its address never shown; each
quality stops 8 s after its last ask; nothing is sent apart from the video."""

import itertools
import logging
import re
import socket
import subprocess
import threading
import time

import numpy as np
import pytest

from koz_agent import video as video_module
from koz_agent.agent import Agent
from koz_agent.analysis import FrameResult, Person
from koz_agent.client import DaybookClient
from koz_agent.clock import FakeClock
from koz_agent.detectors import SimDetector
from koz_agent.devserver import FakeDaybook
from koz_agent.frames import Frame
from koz_agent.overlay import CUSTOMER
from koz_agent.recorder import NO_WINDOW
from koz_agent.rules import Rules
from koz_agent.scene import suggest_zones
from koz_agent.sources import make_sim_sources
from koz_agent.video import (
    HD,
    RETRY_FIRST_S,
    SD,
    CameraVideo,
    VideoPush,
    VideoScene,
    fit,
    hidden,
    live_encoder_args,
    pick_live_encoder,
)
from koz_agent.zones import ZoneSet

from .conftest import T0, encoder_or_none

URL = "srt://relay.test:8890?streamid=publish:koz/3:box:TOKEN1&passphrase=secret0123&pbkeylen=32"


def test_pictures_fit_the_stream():
    assert fit(np.zeros((1080, 1920, 3), np.uint8)).shape == (540, 960, 3)
    assert fit(np.zeros((1080, 1920, 3), np.uint8), SD.max_width).shape == (270, 480, 3)
    assert fit(np.zeros((361, 641, 3), np.uint8)).shape == (360, 640, 3)
    odd = np.zeros((361, 641, 3), np.uint8)[:, :, :]
    assert fit(odd).flags["C_CONTIGUOUS"]


def test_the_address_never_shows():
    said = f"{URL}: Connection refused"
    assert hidden(said) == "srt://… Connection refused"
    assert "secret0123" not in hidden(said) and "TOKEN1" not in hidden(said)


def _arg(args: list[str], name: str) -> str:
    return args[args.index(name) + 1]


def test_the_stream_is_what_browsers_play():
    hd, sd = live_encoder_args("libx264", HD), live_encoder_args("libx264", SD)
    assert _arg(hd, "-profile:v") == "baseline" and _arg(hd, "-bf") == "0"
    assert _arg(hd, "-tune") == "zerolatency"
    assert (_arg(hd, "-preset"), _arg(sd, "-preset")) == ("veryfast", "ultrafast")
    assert _arg(hd, "-g") == _arg(hd, "-keyint_min") == "15"  # a keyframe every second
    assert _arg(sd, "-g") == _arg(sd, "-keyint_min") == "8"
    assert (_arg(hd, "-b:v"), _arg(hd, "-maxrate"), _arg(hd, "-bufsize")) == (
        "1000k",
        "1200k",
        "1200k",
    )
    sd_rate = (_arg(sd, "-b:v"), _arg(sd, "-maxrate"), _arg(sd, "-bufsize"))
    assert sd_rate == ("300k", "360k", "400k")
    openh264 = live_encoder_args("libopenh264", SD)
    assert openh264[:2] == ["-c:v", "libopenh264"]
    assert _arg(openh264, "-profile:v") == "constrained_baseline" and _arg(openh264, "-g") == "8"
    assert (HD.max_width, HD.fps, SD.max_width, SD.fps) == (960, 15.0, 480, 8.0)


class FakeProc:
    def __init__(self, cmd):
        self.cmd = cmd
        self.frames = 0
        self.code = None
        self.broken = False
        self.stdin = self
        self.stderr = None
        self.terminated = False

    def write(self, data):
        if self.broken:
            self.code = 1
            raise BrokenPipeError
        self.frames += 1

    def close(self):
        pass

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        if self.code is None:
            self.code = 0
        return self.code

    def terminate(self):
        self.terminated = True
        self.broken = True

    def kill(self):
        self.code = -9


def test_a_push_sends_the_latest_picture_and_starts_again_after_a_failure(caplog):
    procs: list[FakeProc] = []
    picture = [np.zeros((360, 640, 3), np.uint8)]
    push = VideoPush(
        "nvr:3",
        "ffmpeg",
        "libx264",
        lambda: picture[0],
        popen=lambda cmd, **_kw: procs.append(FakeProc(cmd)) or procs[-1],
    )
    caplog.set_level(logging.INFO)
    push.step(0.0)
    assert procs == []  # no address yet
    push.url = URL
    for i in range(15):
        push.step(i / 15)
    [first] = procs
    assert first.frames == 15 and first.cmd[-1] == URL
    assert _arg(first.cmd, "-s") == "640x360" and _arg(first.cmd, "-r") == "15"
    assert first.cmd[first.cmd.index("-f", first.cmd.index("-i")) + 1] == "mpegts"

    first.broken = True  # the relay went away
    push.step(1.0)
    assert not push.publishing and push.error.startswith("the relay closed the video")
    push.url = URL.replace("TOKEN1", "TOKEN2")
    push.step(1.0 + RETRY_FIRST_S - 0.1)
    assert len(procs) == 1  # waits 2 s
    push.step(1.0 + RETRY_FIRST_S + 0.01)
    assert len(procs) == 2 and "TOKEN2" in procs[1].cmd[-1]  # with the latest address
    procs[1].broken = True
    push.step(3.1)
    push.step(3.1 + 2 * RETRY_FIRST_S - 0.1)
    assert len(procs) == 2  # then 4 s
    push.step(3.1 + 2 * RETRY_FIRST_S + 0.01)
    assert len(procs) == 3

    picture[0] = np.zeros((540, 960, 3), np.uint8)  # the camera changed its size: a new stream
    push.step(8.0)
    assert len(procs) == 4 and _arg(procs[3].cmd, "-s") == "960x540"
    assert "TOKEN" not in caplog.text and "secret0123" not in caplog.text


def test_a_push_says_how_it_goes():
    """§5.5: starting until a second of pictures went, live, slow under 70 % of its frame rate
    over 10 s, failed while it waits to try again."""
    now = [100.0]
    procs: list[FakeProc] = []
    push = VideoPush(
        "nvr:5",
        "ffmpeg",
        "libx264",
        lambda: np.zeros((270, 480, 3), np.uint8),
        quality=SD,
        clock=lambda: now[0],
        popen=lambda cmd, **_kw: procs.append(FakeProc(cmd)) or procs[-1],
    )
    assert push.state() == "starting"  # no address yet
    push.url = URL
    period = 1 / SD.fps

    def run(seconds: float, every: float = period) -> None:
        end = now[0] + seconds
        while now[0] < end - 1e-9:
            push.step(now[0])
            now[0] += every

    run(0.5)
    assert push.publishing and push.state() == "starting"
    assert _arg(procs[0].cmd, "-r") == "8" and _arg(procs[0].cmd, "-b:v") == "300k"
    run(1.0)
    assert push.state() == "live" and push.status()["fps"] == pytest.approx(8.0, abs=0.3)
    run(12.0)
    assert push.state() == "live"  # 10 s at its full rate
    run(10.5, every=1 / 4)  # the PC can only manage 4 a second now
    assert push.state() == "slow" and push.status()["state"] == "slow"
    run(10.5)
    assert push.state() == "live"
    picture = push.picture
    push.picture = lambda: None  # the camera stalled: nothing fresh to send
    run(11.0)
    assert push.state() == "starting"  # not slow: the box could send, the camera gave nothing
    push.picture = picture
    run(1.0)
    assert push.state() == "live"  # back: judged on its own pictures again
    procs[0].broken = True
    run(period)
    assert push.state() == "failed" and push.status()["error"]
    now[0] += RETRY_FIRST_S + 0.1
    assert push.state() == "starting"  # trying again


def test_stopping_never_waits_for_ffmpeg():
    """The control lane stops a push on its way (``stop(wait=False)``): even a push stuck
    writing to a stalled network ends by itself, its ffmpeg ended."""
    release = threading.Event()

    class StuckProc(FakeProc):
        def write(self, data):
            self.frames += 1
            if self.frames > 2:
                release.wait(10)  # the network stalled: the pipe is full
                if self.broken:
                    raise BrokenPipeError

        def terminate(self):
            super().terminate()
            release.set()

    procs: list[StuckProc] = []
    push = VideoPush(
        "nvr:3",
        "ffmpeg",
        "libx264",
        lambda: np.zeros((270, 480, 3), np.uint8),
        quality=SD,
        popen=lambda cmd, **_kw: procs.append(StuckProc(cmd)) or procs[-1],
    )
    push.url = URL
    push.start()
    deadline = time.monotonic() + 5
    while not (procs and procs[0].frames > 2) and time.monotonic() < deadline:
        time.sleep(0.01)
    started = time.monotonic()
    push.stop(wait=False)
    assert time.monotonic() - started < 0.1
    push._thread.join(timeout=5)
    assert not push._thread.is_alive() and procs[0].terminated and not push.publishing
    push.stop(wait=False)  # again, from any thread: nothing happens
    push.stop()


def test_both_qualities_come_from_the_same_pictures():
    """One scene per camera: the flow runs once per new picture, whichever quality asks, and a
    picture asked for again (the camera gives fewer than the video's rate) is drawn again from
    the same place, never followed again."""
    clock = FakeClock(T0)
    [source, _door] = make_sim_sources("demo", 1, clock, threaded=False, start=T0)
    scene = VideoScene()
    steps = []
    follow = scene.follower.step
    scene.follower.step = lambda *a: steps.append(a[1]) or follow(*a)
    frame = source.latest()
    zones = ZoneSet.from_json(suggest_zones()["sim:counter"]["zones"])
    rules = Rules()
    hd = scene.picture(HD, frame, None, None, zones, rules, T0)
    sd = scene.picture(SD, frame, None, None, zones, rules, T0 + 0.05)
    again = scene.picture(HD, frame, None, None, zones, rules, T0 + 0.07)
    assert hd.shape == (540, 960, 3) and sd.shape == (270, 480, 3) and len(steps) == 1
    assert np.array_equal(hd, again)
    assert not hd[int(0.44 * 540), int(0.26 * 960)].any()  # the mask m1, in black
    later = Frame(image=frame.image, t=frame.t + 0.1, seq=frame.seq + 1)
    scene.picture(SD, later, None, None, zones, rules, T0 + 0.1)
    assert len(steps) == 2


def _zone(zone_id: str, kind: str, *points, inside: str | None = None) -> dict:
    data = {"id": zone_id, "kind": kind, "points": [list(p) for p in points]}
    return {**data, "in": inside} if inside else data


def test_nothing_is_drawn_for_zones():
    zones = ZoneSet.from_json(
        [
            _zone("q1", "queue", (0.1, 0.6), (0.9, 0.6), (0.9, 0.95), (0.1, 0.95)),
            _zone("s1", "staff", (0.1, 0.2), (0.9, 0.2), (0.9, 0.4), (0.1, 0.4)),
            _zone("l1", "line", (0.2, 0.5), (0.8, 0.5), inside="left"),
            _zone("f1", "floor", (0.0, 0.5), (1.0, 0.5), (1.0, 1.0), (0.0, 1.0)),
        ]
    )
    rng = np.random.default_rng(2)
    image = rng.integers(0, 255, (540, 960, 3), dtype=np.uint8)
    frame = Frame(image=image, t=10.0, seq=1)
    out = VideoScene().picture(HD, frame, None, None, zones, Rules(), 10.0)
    assert np.array_equal(out, image) and out is not image


def test_masks_then_blur_then_boxes():
    """§13.3: the boxes are drawn over the masked and blurred picture, heads blurred where the
    people are in that very picture."""
    rng = np.random.default_rng(4)
    image = rng.integers(0, 255, (540, 960, 3), dtype=np.uint8)
    box = (0.30, 0.20, 0.40, 0.80)
    person = Person(
        track=7,
        box=box,
        foot=(0.35, 0.8),
        role="customer",
        zone=None,
        in_queue=False,
        in_staff=True,  # a pharmacist zone exists: customers in peach
        wait_s=None,
    )
    zones = ZoneSet.from_json(
        [
            _zone("m1", "mask", (0.2, 0.4), (0.32, 0.4), (0.32, 0.6), (0.2, 0.6)),
            _zone("s1", "staff", (0.6, 0.1), (0.9, 0.1), (0.9, 0.3), (0.6, 0.3)),
        ]
    )
    frame = Frame(image=image, t=5.0, seq=3)
    scene = VideoScene()
    result = FrameResult(t=5.0, w=960, h=540, people=[person])
    scene.picture(HD, frame, frame, result, zones, Rules(privacy_blur=True), 5.0)
    out = scene.picture(HD, frame, frame, result, zones, Rules(privacy_blur=True), 5.5)
    assert _near(out[round(0.5 * 540), round(0.30 * 960)], CUSTOMER)  # the line over the mask
    assert not out[round(0.5 * 540), round(0.24 * 960)].any()  # the mask, black
    head = out[round(0.24 * 540) : round(0.30 * 540), round(0.33 * 960) : round(0.37 * 960)]
    raw = image[round(0.24 * 540) : round(0.30 * 540), round(0.33 * 960) : round(0.37 * 960)]
    assert head.astype(float).std() < raw.astype(float).std() / 3  # blurred
    plain = scene.picture(SD, frame, frame, result, zones, Rules(privacy_blur=False), 5.6)
    assert plain.shape == (270, 480, 3)
    small_head = plain[round(0.24 * 270) : round(0.30 * 270), round(0.33 * 480) : round(0.37 * 480)]
    assert small_head.astype(float).std() > 20  # no blur asked: the head as it is


def _near(pixel, color, tol: int = 10) -> bool:
    return all(abs(int(a) - int(b)) <= tol for a, b in zip(pixel, color, strict=True))


class FakePush:
    made: list["FakePush"] = []

    def __init__(self, key, ffmpeg, encoder, picture, *, quality, **_kw):
        self.key, self.picture, self.quality = key, picture, quality
        self.fps = quality.fps
        self.name = f"{key} {quality.name}"
        self.started = False
        self.stopped_at: float | None = None
        self.urls: list[str] = []
        self.url = ""
        FakePush.made.append(self)

    def start(self):
        self.started = True

    def stop(self, wait=True):
        if self.stopped_at is None:
            self.stopped_at = FakePush.clock.time()

    def state(self):
        return "live"

    def status(self):
        return {"fps": self.fps, "state": "live", "error": None}

    def __setattr__(self, name, value):
        if name == "url" and value:
            self.__dict__.setdefault("urls", []).append(value)
        super().__setattr__(name, value)


def _paired_box(clock, fake, **kwargs):
    fake.codes = {"KOZ-7F3K-92QD"}
    transport = fake.transport()
    reply = DaybookClient("https://daybook.test", clock=clock, transport=transport).pair(
        "KOZ-7F3K-92QD", {"hostname": "KASSA-PC", "os": "Windows 11", "version": "0.4.0"}
    )
    client = DaybookClient("https://daybook.test", reply["token"], clock=clock, transport=transport)
    return Agent(
        clock=clock,
        sources=make_sim_sources("demo", 1, clock, threaded=False, start=T0),
        detector_for=lambda _source: SimDetector(),
        client=client,
        ffmpeg="ffmpeg",
        video_encoder="libx264",
        **kwargs,
    )


def _run(box, fake, clock, seconds: float, *, configure: bool = True) -> None:
    configured = False
    for _ in range(int(seconds / 0.1)):
        clock.advance(0.1)
        if configure and not configured and fake.cameras:
            for key, suggestion in suggest_zones().items():
                fake.set_camera(
                    key, role=suggestion["role"], zones=suggestion["zones"], enabled=True
                )
            configured = True
        box.tick()
        box.net_tick()


def test_the_box_publishes_only_what_daybook_asks_for(monkeypatch):
    """hd and sd of the counter and sd of the door while asked: a push each, at its size and
    rate, each stopping 8 s after its own last ask; no boxes sent apart from the video."""
    FakePush.made = []
    monkeypatch.setattr(video_module, "VideoPush", FakePush)
    clock = FakeClock(T0)
    FakePush.clock = clock
    fake = FakeDaybook(clock)
    box = _paired_box(clock, fake)
    window = (T0 + 30, T0 + 60)
    hd_until = T0 + 45

    def asked(t):
        if not window[0] <= t < window[1]:
            return {}
        out = {("sim:counter", "sd"): f"{URL}&sd&n={int(t)}", ("sim:door", "sd"): f"{URL}&d"}
        if t < hd_until:
            out[("sim:counter", "hd")] = f"{URL}&hd&n={int(t)}"
        return out

    fake.video = asked
    _run(box, fake, clock, 50)
    payload = fake.lives[-1]["payload"]
    assert payload["agent"]["video"] is True and payload["agent"]["video_v"] == 2
    states = {c["key"]: c.get("video") for c in payload["cameras"]}
    assert states == {"sim:counter": {"hd": "live", "sd": "live"}, "sim:door": {"sd": "live"}}
    status = {c["key"]: c["video"] for c in box.status()["cameras"]}
    assert status["sim:door"] == {"sd": {"fps": 8.0, "state": "live", "error": None}}
    pictures = {(p.key, p.quality.name): p.picture() for p in FakePush.made}
    assert pictures[("sim:counter", "hd")].shape == (540, 960, 3)
    assert pictures[("sim:counter", "sd")].shape == (270, 480, 3)
    assert pictures[("sim:door", "sd")].shape == (270, 480, 3)
    _run(box, fake, clock, 8, configure=False)
    states = {c["key"]: c.get("video") for c in fake.lives[-1]["payload"]["cameras"]}
    assert states["sim:counter"] == {"sd": "live"}  # hd no longer asked: stopped
    _run(box, fake, clock, 32, configure=False)

    made = {(p.key, p.quality.name): p for p in FakePush.made}
    assert set(made) == {("sim:counter", "hd"), ("sim:counter", "sd"), ("sim:door", "sd")}
    assert len(FakePush.made) == 3  # one push each, kept while asked
    assert (made["sim:counter", "hd"].fps, made["sim:counter", "sd"].fps) == (15.0, 8.0)
    assert all(p.started for p in FakePush.made)
    hd, sd = made["sim:counter", "hd"], made["sim:counter", "sd"]
    assert len(set(sd.urls)) >= 10 and "&sd&" in sd.urls[-1]  # the latest address of each
    assert hd_until + 6 <= hd.stopped_at <= hd_until + 10.5  # 8 s after its last ask
    assert window[1] + 6 <= sd.stopped_at <= window[1] + 10.5
    assert hd.stopped_at < sd.stopped_at
    assert not box.video and not box.video_asked
    assert not fake.boxes and not fake.frames  # nothing apart from the video
    lives = [live["at"] for live in fake.lives]
    gaps = [b - a for a, b in itertools.pairwise(lives) if window[0] <= a < window[1]]
    assert gaps and max(gaps) <= 2.3  # live/ every 2 s while asked
    assert "video" not in fake.lives[-1]["payload"]["cameras"][0]  # none published: absent


def test_a_0_10_server_gets_hd_video(monkeypatch):
    """A 0.10.0 server knows nothing of ``video_v`` and names no quality: hd."""
    FakePush.made = []
    monkeypatch.setattr(video_module, "VideoPush", FakePush)
    clock = FakeClock(T0)
    FakePush.clock = clock
    fake = FakeDaybook(clock)
    box = _paired_box(clock, fake)
    fake.video = lambda t: {"sim:counter": URL} if t >= T0 + 20 else {}
    _run(box, fake, clock, 30)
    [push] = FakePush.made
    assert (push.key, push.quality.name, push.url) == ("sim:counter", "hd", URL)
    assert push.picture().shape == (540, 960, 3)


def test_the_control_lane_can_stop_video_its_own_way(monkeypatch):
    """An ask without a quality (as 0.3 stored them) is hd; a camera's ``stop`` wrapped to run on
    a thread of its own (the lanes' ``Stopper``) is called without arguments."""
    FakePush.made = []
    monkeypatch.setattr(video_module, "VideoPush", FakePush)
    clock = FakeClock(T0)
    FakePush.clock = clock
    box = Agent(
        clock=clock,
        sources=make_sim_sources("demo", 1, clock, threaded=False, start=T0),
        detector_for=lambda _source: SimDetector(),
        ffmpeg="ffmpeg",
        video_encoder="libx264",
    )
    box.video_asked["sim:counter"] = (URL, T0)
    box._update_video(T0)
    [push] = FakePush.made
    assert push.quality.name == "hd" and set(box.video) == {"sim:counter"}
    stopped = []
    box.video["sim:counter"].stop = lambda: stopped.append(True)  # what Stopper.adopt does
    box._update_video(T0 + 9)
    assert stopped == [True] and box.video == {}


def test_a_box_without_video_says_so():
    clock = FakeClock(T0)
    box = Agent(
        clock=clock,
        sources=make_sim_sources("demo", 1, clock, threaded=False, start=T0),
        detector_for=lambda _source: SimDetector(),
    )
    agent = box._live_payload(T0)["agent"]
    assert box.can_video is False and agent["video"] is False and "video_v" not in agent


def test_a_camera_video_starts_and_stops_its_qualities_without_waiting():
    made: list[FakeProc] = []
    video = CameraVideo(
        "nvr:3",
        "ffmpeg",
        "libx264",
        lambda quality: np.zeros((2, 2, 3), np.uint8),
        popen=lambda cmd, **_kw: made.append(FakeProc(cmd)) or made[-1],
    )
    video.ask({"hd": URL, "sd": URL, "uhd": URL})  # a quality it doesn't know is left out
    assert set(video.pushes) == {"hd", "sd"} and video.fps == 15.0
    sd = video.pushes["sd"]
    started = time.monotonic()
    video.ask({"hd": URL + "&2"})
    assert time.monotonic() - started < 0.1 and set(video.pushes) == {"hd"} and sd.stopped
    assert video.pushes["hd"].url.endswith("&2")
    started = time.monotonic()
    video.stop()  # as the control lane does: at once
    assert time.monotonic() - started < 0.1 and video.pushes["hd"].stopped
    video.stop(wait=True)  # the end of a run
    assert not video.pushes["hd"]._thread.is_alive()


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _listen(ffmpeg: str, port: int, secret: str, path) -> subprocess.Popen:
    return subprocess.Popen(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            f"srt://127.0.0.1:{port}?mode=listener&passphrase={secret}&pbkeylen=32",
            "-c",
            "copy",
            "-f",
            "mpegts",
            str(path),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )


@pytest.mark.ffmpeg
def test_real_pushes_reach_srt_listeners(tmp_path):
    """An hd and an sd push of one camera, to two listeners: each H.264 constrained baseline
    at its size and frame rate."""
    ffmpeg, _encoder = encoder_or_none()
    encoder = pick_live_encoder(ffmpeg)
    if not encoder:
        pytest.skip("this ffmpeg can't publish live video (no SRT or no encoder)")
    secret = "pharmacy0123456789"
    ports = {"hd": _free_udp_port(), "sd": _free_udp_port()}
    received = {q: tmp_path / f"{q}.ts" for q in ports}
    listeners = [_listen(ffmpeg, ports[q], secret, received[q]) for q in ports]
    rng = np.random.default_rng(3)
    camera = rng.integers(0, 255, (720, 1280, 3), dtype=np.uint8)
    try:
        time.sleep(0.8)
        video = CameraVideo(
            "nvr:3", ffmpeg, encoder, lambda quality: fit(camera, quality.max_width)
        )
        video.ask(
            {
                q: f"srt://127.0.0.1:{port}?passphrase={secret}&pbkeylen=32&latency=200000"
                for q, port in ports.items()
            }
        )
        time.sleep(3.0)
        rates = {q: push.rate() for q, push in video.pushes.items()}
        states = video.states()
        video.stop(wait=True)
        for listener in listeners:
            listener.wait(timeout=15)
    finally:
        for listener in listeners:
            if listener.poll() is None:
                listener.kill()
    assert rates["hd"] >= 12 and rates["sd"] >= 6.5, rates
    assert states == {"hd": "live", "sd": "live"}
    for q, size, fps in (("hd", "960x540", "15"), ("sd", "480x270", "8")):
        probe = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(received[q])],
            capture_output=True,
            text=True,
            creationflags=NO_WINDOW,
        )
        assert re.search(
            rf"Video: h264 \(Constrained Baseline\).*{size}.*, {fps} fps", probe.stderr
        ), probe.stderr
