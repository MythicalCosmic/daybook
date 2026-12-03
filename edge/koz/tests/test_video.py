"""Live video to Daybook's relay (docs/KOZ.md §13.3): a push per camera asked for, the latest
masked picture 15 times a second as H.264 over SRT, retried with backoff, its address never shown;
the boxes go along without a picture; the push stops 10 s after the last ask."""

import itertools
import logging
import re
import socket
import subprocess
import time

import numpy as np
import pytest

from koz_agent import agent as agent_module
from koz_agent.agent import Agent
from koz_agent.client import DaybookClient
from koz_agent.clock import FakeClock
from koz_agent.detectors import SimDetector
from koz_agent.devserver import FakeDaybook
from koz_agent.recorder import NO_WINDOW
from koz_agent.scene import suggest_zones
from koz_agent.sources import make_sim_sources
from koz_agent.video import (
    RETRY_FIRST_S,
    VideoPush,
    fit,
    hidden,
    live_encoder_args,
    pick_live_encoder,
)

from .conftest import T0, encoder_or_none

URL = "srt://relay.test:8890?streamid=publish:koz/3:box:TOKEN1&passphrase=secret0123&pbkeylen=32"


def test_pictures_fit_the_stream():
    assert fit(np.zeros((1080, 1920, 3), np.uint8)).shape == (540, 960, 3)
    assert fit(np.zeros((361, 641, 3), np.uint8)).shape == (360, 640, 3)
    odd = np.zeros((361, 641, 3), np.uint8)[:, :, :]
    assert fit(odd).flags["C_CONTIGUOUS"]


def test_the_address_never_shows():
    said = f"{URL}: Connection refused"
    assert hidden(said) == "srt://… Connection refused"
    assert "secret0123" not in hidden(said) and "TOKEN1" not in hidden(said)


def test_the_stream_is_what_browsers_play():
    x264 = live_encoder_args("libx264", 15)
    assert x264[x264.index("-profile:v") + 1] == "baseline" and x264[x264.index("-bf") + 1] == "0"
    assert x264[x264.index("-g") + 1] == "15"  # a keyframe every second
    assert live_encoder_args("libopenh264", 15)[:2] == ["-c:v", "libopenh264"]


class FakeProc:
    def __init__(self, cmd):
        self.cmd = cmd
        self.frames = 0
        self.code = None
        self.broken = False
        self.stdin = self
        self.stderr = None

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
    assert first.cmd[first.cmd.index("-s") + 1] == "640x360"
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
    assert len(procs) == 4 and procs[3].cmd[procs[3].cmd.index("-s") + 1] == "960x540"
    assert "TOKEN" not in caplog.text and "secret0123" not in caplog.text


class FakePush:
    made: list["FakePush"] = []

    def __init__(self, key, ffmpeg, encoder, picture, **_kw):
        self.key, self.picture, self.url = key, picture, ""
        self.started = self.stopped = False
        self.urls: list[str] = []
        FakePush.made.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def status(self):
        return {"fps": 15.0, "error": None}

    def __setattr__(self, name, value):
        if name == "url" and value:
            self.__dict__.setdefault("urls", []).append(value)
        super().__setattr__(name, value)


def test_the_box_publishes_only_what_daybook_asks_for(monkeypatch):
    FakePush.made = []
    monkeypatch.setattr(agent_module, "VideoPush", FakePush)
    clock = FakeClock(T0)
    fake = FakeDaybook(clock)
    fake.codes = {"KOZ-7F3K-92QD"}
    transport = fake.transport()
    reply = DaybookClient("https://daybook.test", clock=clock, transport=transport).pair(
        "KOZ-7F3K-92QD", {"hostname": "KASSA-PC", "os": "Windows 11", "version": "0.3.0"}
    )
    client = DaybookClient("https://daybook.test", reply["token"], clock=clock, transport=transport)
    box = Agent(
        clock=clock,
        sources=make_sim_sources("demo", 1, clock, threaded=False, start=T0),
        detector_for=lambda _source: SimDetector(),
        client=client,
        ffmpeg="ffmpeg",
        video_encoder="libx264",
    )
    window = (T0 + 30, T0 + 60)
    fake.video = lambda t: (
        {"sim:counter": f"{URL}&n={int(t)}"} if window[0] <= t < window[1] else {}
    )
    configured = False
    for _ in range(int(90 / 0.1)):
        clock.advance(0.1)
        if not configured and fake.cameras:
            for key, suggestion in suggest_zones().items():
                fake.set_camera(
                    key, role=suggestion["role"], zones=suggestion["zones"], enabled=True
                )
            configured = True
        box.tick()
        box.net_tick()
    assert fake.lives[0]["payload"]["agent"]["video"] is True
    [push] = FakePush.made
    assert push.key == "sim:counter" and push.started and push.stopped
    assert len(set(push.urls)) >= 10  # the address of every live/ answer, the latest kept
    lives = [live["at"] for live in fake.lives]
    asked = [b - a for a, b in itertools.pairwise(lives) if window[0] <= a < window[1]]
    assert asked and max(asked) <= 2.3  # live/ every 2 s while asked
    boxes = fake.boxes
    times = [b["at"] for b in boxes]
    assert boxes and {b["key"] for b in boxes} == {"sim:counter"} and not fake.frames
    assert min(times) >= window[0] and max(times) <= window[1] + 12  # stops 10 s after
    gaps = [b - a for a, b in itertools.pairwise(times)]
    assert min(gaps) >= 0.24 and boxes[len(boxes) // 2]["meta"]["people"]

    picture = push.picture()  # what the push sends: the camera's picture, even sides, masked
    assert picture is None or (picture.shape[1] % 2 == 0 and picture.shape[1] <= 960)


def test_a_box_without_video_says_so(monkeypatch):
    monkeypatch.setattr(agent_module, "VideoPush", FakePush)
    clock = FakeClock(T0)
    box = Agent(
        clock=clock,
        sources=make_sim_sources("demo", 1, clock, threaded=False, start=T0),
        detector_for=lambda _source: SimDetector(),
    )
    assert box.can_video is False and box._live_payload(T0)["agent"]["video"] is False


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.mark.ffmpeg
def test_a_real_push_reaches_an_srt_listener(tmp_path):
    ffmpeg, _encoder = encoder_or_none()
    encoder = pick_live_encoder(ffmpeg)
    if not encoder:
        pytest.skip("this ffmpeg can't publish live video (no SRT or no encoder)")
    port = _free_udp_port()
    secret = "pharmacy0123456789"
    received = tmp_path / "received.ts"
    listener = subprocess.Popen(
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
            str(received),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )
    try:
        time.sleep(0.8)
        rng = np.random.default_rng(3)
        push = VideoPush(
            "nvr:3",
            ffmpeg,
            encoder,
            lambda: rng.integers(0, 255, (360, 640, 3), dtype=np.uint8),
        )
        push.url = f"srt://127.0.0.1:{port}?passphrase={secret}&pbkeylen=32&latency=200000"
        push.start()
        time.sleep(3.0)
        rate = push.rate()
        push.stop()
        listener.wait(timeout=15)
    finally:
        if listener.poll() is None:
            listener.kill()
    assert rate >= 10, rate
    probe = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(received)],
        capture_output=True,
        text=True,
        creationflags=NO_WINDOW,
    )
    assert re.search(r"Video: h264 \(Constrained Baseline\).*640x360", probe.stderr), probe.stderr
