"""The detector pool and plan (§12.4), predicted frames (§12.2 ``predict=1``), and the NVR path at
24 channels: the RTSP port, typed channel lists, HTTPS redirects, the main-stream fallback and the
fake NVR of devtools/."""

from __future__ import annotations

import importlib.util
import threading
import time
from pathlib import Path

import httpx
import numpy as np
import pytest

from koz_agent import cli, detectors
from koz_agent.agent import Agent, CameraConfig
from koz_agent.clock import FakeClock
from koz_agent.detectors import DetectorError, DetectorPool, SimDetector, plan_detectors
from koz_agent.frames import Detection
from koz_agent.nvr import NvrClient, live_url, parse_channel_list, parse_rtsp_port
from koz_agent.scene import suggest_zones
from koz_agent.sources import NvrSource, make_sim_sources

from .conftest import T0

# --- the pool --------------------------------------------------------------------------------


class FakeYolox:
    def __init__(self, path, *, device="cpu", label="YOLOX-tiny", delay=0.0, **_kw):
        self.path, self.device, self.label, self.delay = path, device, label, delay
        self.last_ms = 0.0

    @property
    def full_name(self):
        return self.label.lower()

    def detect_image(self, image):
        time.sleep(self.delay)
        return [Detection((0, 0, 10, 20), 0.9)]


def test_pool_gives_each_picture_to_the_first_free_detector():
    gpu, cpu = FakeYolox("g", device="cuda", delay=0.01), FakeYolox("c", delay=0.03)
    pool = DetectorPool([gpu, cpu])
    assert (pool.size, pool.device, pool.full_name) == (2, "cuda", "yolox-tiny")
    image = np.zeros((10, 10, 3), np.uint8)
    pool.detect_image(image)
    assert pool.counts == [1, 0]  # alone, the GPU takes it
    threads = [threading.Thread(target=pool.detect_image, args=(image,)) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(pool.counts) == 13 and pool.counts[0] > pool.counts[1] > 0
    with pytest.raises(ValueError):
        DetectorPool([])


# --- the plan --------------------------------------------------------------------------------


@pytest.fixture
def fake_plan(monkeypatch):
    rates = {}
    monkeypatch.setattr(detectors, "YoloxDetector", FakeYolox)
    monkeypatch.setattr(detectors, "_rate", lambda d, seconds=1.0: rates[f"{d.device}-{d.path}"])

    def plan(cuda: bool, **kwargs):
        monkeypatch.setattr(detectors, "cuda_available", lambda: cuda)
        return plan_detectors(lambda name: name, **kwargs)

    return rates, plan


def test_plan_on_the_cpu_is_one_quiet_tiny(fake_plan):
    _rates, plan = fake_plan
    got = plan(False)
    assert got.pool.size == 1 and got.pool.device == "cpu" and got.budget == 6.0
    assert got.note == "YOLOX-tiny on the CPU"
    with pytest.raises(DetectorError):
        plan(False, device="cuda")


def test_plan_takes_yolox_s_on_a_fast_gpu_and_tiny_on_a_slow_one(fake_plan):
    rates, plan = fake_plan
    rates.update({"cuda-tiny": 400.0, "cuda-s": 220.0, "cpu-tiny": 18.0})
    fast = plan(True)
    assert fast.note == "YOLOX-s on CUDA" and fast.pool.size == 1 and fast.budget == 176.0
    assert fast.precise is None  # YOLOX-s everywhere already
    rates.update({"cuda-tiny": 50.0, "cuda-s": 13.0})
    slow = plan(True)
    assert slow.note == "YOLOX-tiny on CUDA, YOLOX-s for the counters" and slow.budget == 40.0
    assert slow.precise.full_name == "yolox-s" and slow.precise_cost == pytest.approx(50 / 13)
    rates.update({"cuda-s": 5.0})  # too slow to stand beside tiny
    slower = plan(True)
    assert slower.note == "YOLOX-tiny on CUDA" and slower.precise is None
    rates.update({"cuda-s": 13.0})
    helped = plan(True, cpu_helpers=1)
    assert helped.pool.size == 2 and [d.device for d in helped.pool.detectors] == ["cuda", "cpu"]
    assert helped.budget == round((50 + 18) * 0.8)
    assert plan(True, model="s").note == "YOLOX-s on CUDA"
    assert plan(True, model="tiny").precise is None  # asked for tiny alone
    cpu = plan(True, device="cpu")
    assert cpu.pool.device == "cpu" and cpu.precise is None


def test_plan_max_takes_yolox_s_everywhere_and_yolox_m_at_the_counters(fake_plan):
    rates, plan = fake_plan
    rates.update({"cuda-tiny": 176.0, "cuda-s": 65.0, "cuda-m": 34.0, "cpu-tiny": 18.0})
    got = plan(True, model="max")
    assert got.note == "YOLOX-s on CUDA, YOLOX-m for the counters" and got.budget == 52.0
    assert got.pool.full_name == "yolox-s" and got.precise.full_name == "yolox-m"
    assert got.precise_cost == pytest.approx(65 / 34)
    rates.update({"cuda-m": 4.0})  # too slow: YOLOX-s on the counters too
    assert plan(True, model="max").note == "YOLOX-s on CUDA"
    on_cpu = plan(False, model="max")  # no GPU: the CPU keeps its quiet tiny
    assert on_cpu.note == "YOLOX-tiny on the CPU" and on_cpu.precise is None


def test_plan_falls_back_to_the_cpu_when_the_gpu_fails(fake_plan, monkeypatch):
    rates, plan = fake_plan
    rates.update({"cpu-tiny": 18.0})

    class Broken(FakeYolox):
        def __init__(self, path, *, device="cpu", **kw):
            if device == "cuda":
                raise RuntimeError("CUDA failure 35")
            super().__init__(path, device=device, **kw)

    monkeypatch.setattr(detectors, "YoloxDetector", Broken)
    assert plan(True).pool.device == "cpu"
    with pytest.raises(DetectorError):
        plan(True, device="cuda")


# --- predicted frames ------------------------------------------------------------------------


def test_predicted_frames_move_boxes_along_their_track_between_analyses():
    clock = FakeClock(T0 + 30)
    defaults = {
        key: CameraConfig(name=s["name"], role=s["role"], enabled=True, zones=s["zones"])
        for key, s in suggest_zones().items()
    }
    agent = Agent(
        clock=clock,
        sources=make_sim_sources("demo", 1, clock, threaded=False, start=T0),
        detector_for=lambda _s: SimDetector(),
        defaults=defaults,
    )
    for _ in range(40):
        clock.advance(0.25)
        agent.tick()
    cam = agent.cams["sim:door"]
    plain = agent.live_state("sim:door")
    clock.advance(0.3)  # the source renders a newer picture; nobody analyses it yet
    cam.source.latest()
    still = agent.live_state("sim:door")
    moved = agent.live_state("sim:door", predict=True)
    assert still.seq == plain.seq and "predicted" not in still.meta
    assert moved.predicted and moved.meta["predicted"] and moved.seq > plain.seq
    walkers = [p for p in cam.result.people if abs(p.vx) + abs(p.vy) > 0.01]
    if walkers:  # someone moving: their box went along their velocity
        p = walkers[0]
        after = next(m for m in moved.meta["people"] if m["track"] == p.track)
        assert after["box"][0] == pytest.approx(p.box[0] + p.vx * 0.3, abs=2e-3)
    clock.advance(1.5)  # too long after the analysis: the analysed frame again
    cam.source.latest()
    assert agent.live_state("sim:door", predict=True).predicted is False


# --- the NVR ---------------------------------------------------------------------------------


def test_channel_lists_and_the_rtsp_port():
    assert parse_channel_list("1-24") == list(range(1, 25))
    assert parse_channel_list(" 3, 1,5-6,5") == [1, 3, 5, 6]
    for bad in ("", "0-3", "70", "a-b"):
        with pytest.raises(ValueError):
            parse_channel_list(bad)
    xml = (
        "<AdminAccessProtocolList><AdminAccessProtocol><id>1</id><protocol>HTTP</protocol>"
        "<portNo>80</portNo></AdminAccessProtocol><AdminAccessProtocol><id>4</id>"
        "<protocol>RTSP</protocol><portNo>8554</portNo></AdminAccessProtocol>"
        "</AdminAccessProtocolList>"
    )
    assert parse_rtsp_port(xml) == 8554
    assert parse_rtsp_port("<AdminAccessProtocolList/>") is None


def test_the_nvr_client_follows_a_redirect_to_https_on_the_same_host_only():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.scheme == "http" and request.url.host == "192.168.0.250":
            return httpx.Response(302, headers={"Location": "https://192.168.0.250/doc/index.html"})
        if request.url.host == "evil.example":
            return httpx.Response(200, text="<x/>")
        return httpx.Response(
            200, text="<Time><localTime>2026-11-30T09:00:00+05:00</localTime></Time>"
        )

    client = NvrClient("192.168.0.250", "admin", "x", transport=httpx.MockTransport(handler))
    assert client.time().offset_s == 5 * 3600
    assert seen[-1].startswith("https://192.168.0.250/ISAPI/System/time")
    other = NvrClient(
        "192.168.0.251",
        "admin",
        "x",
        transport=httpx.MockTransport(
            lambda r: httpx.Response(302, headers={"Location": "https://evil.example/"})
        ),
    )
    with pytest.raises(Exception, match="HTTP 302"):
        other.time()


def test_a_dead_sub_stream_tries_the_main_stream_but_an_outage_never_switches():
    sub = live_url("127.0.0.1", 7, "admin", "pw", port=8554)
    main = live_url("127.0.0.1", 7, "admin", "pw", port=8554, stream=1)
    assert sub.endswith("/Streaming/Channels/702") and main.endswith("/Streaming/Channels/701")
    source = NvrSource("nvr:7", "Kassa", sub, 7, login_check=lambda: True, main_url=main)
    assert source.fallback() is True and source._target == main and source.on_main
    assert source.fallback() is True and source._target == sub and not source.on_main
    assert source.fallback() is False  # one round trip, then the sub-stream for good
    worked = NvrSource("nvr:8", "Zal", sub, 8, main_url=main)
    worked.ever_opened = True  # it streamed before: a drop is an outage
    assert worked.fallback() is False and worked._target == sub
    on_main = NvrSource("nvr:9", "Ombor", sub, 9, main_url=main)
    assert on_main.fallback() is True
    on_main.ever_opened = True  # the main stream works: it stays
    assert on_main.fallback() is False and on_main._target == main
    assert NvrSource("nvr:10", "Kirish", sub, 10).fallback() is False


def test_sources_suggest_zones_for_a_wall(capsys):
    assert cli.main(["sources", "--suggest-zones", "--sim-cameras", "4"]) == 0
    out = capsys.readouterr().out
    assert '"sim:cam-04"' in out and '"Kirish 2"' in out


# --- the fake NVR (devtools) -----------------------------------------------------------------


def _fake_nvr():
    path = Path(__file__).resolve().parents[1] / "devtools" / "fake_nvr.py"
    spec = importlib.util.spec_from_file_location("fake_nvr", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_fake_nvr_speaks_isapi_with_digest_auth_and_locks_after_five_wrong_logins(tmp_path):
    fake = _fake_nvr()
    names = {str(i): f"Kamera {i}" for i in range(1, 25)}
    isapi = fake.FakeIsapi(24, names, "admin", "fake-pass-1", listing=True, dead={5})
    isapi.rtsp_port = 8554
    server = fake.serve_isapi(isapi, tmp_path, 0)
    port = server.server_address[1]
    try:
        client = NvrClient("127.0.0.1", "admin", "fake-pass-1", port=port)
        channels = client.channels()
        assert len(channels) == 24 and channels[0].name == "Kamera 1"
        assert channels[4].online is False and channels[0].online is True
        assert client.rtsp_port() == 8554 and client.time().offset_s is not None
        client.close()
        for _ in range(5):
            wrong = NvrClient("127.0.0.1", "admin", "nope", port=port)
            with pytest.raises(Exception, match="wrong NVR login"):
                wrong.time()
            wrong.close()
        locked = NvrClient("127.0.0.1", "admin", "fake-pass-1", port=port)
        with pytest.raises(Exception, match="wrong NVR login"):
            locked.time()  # even the right password, like a locked Hikvision account
        locked.close()
        assert any("locked" in line for line in isapi.log)
    finally:
        server.shutdown()
    config = fake.mediamtx_config(tmp_path, 8554, "admin", "fake-pass-1", {5})
    assert "Streaming/Channels/501" in config and "rtspAuthMethods: [digest]" in config
    assert "127.0.0.1:8554" in config


def test_nvr_set_with_typed_channels_when_the_nvr_cannot_list_them(tmp_path, monkeypatch, capsys):
    fake = _fake_nvr()
    isapi = fake.FakeIsapi(24, {}, "admin", "fake-pass-2", listing=False, dead=set())
    isapi.rtsp_port = 8564
    server = fake.serve_isapi(isapi, tmp_path, 0)
    port = str(server.server_address[1])
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt="": "fake-pass-2")
    try:
        assert cli.main(["nvr", "set", "127.0.0.1", "--port", port, "--user", "admin"]) == 0
        out = capsys.readouterr().out
        assert "Could not check the login now" in out  # no list, no --channels: saved anyway
        assert (
            cli.main(
                ["nvr", "set", "127.0.0.1", "--port", port, "--user", "admin", "--channels", "1-4"]
            )
            == 0
        )
        out = capsys.readouterr().out
        assert "Login OK" in out and "4 channels as typed" in out
        from koz_agent.settings import Settings

        nvr = Settings.load(cli._paths()["settings"]).nvr("127.0.0.1")
        assert nvr.manual_channels and [c["id"] for c in nvr.channels] == [1, 2, 3, 4]
        assert nvr.channels[0]["name"] == "Kamera 1" and nvr.rtsp_port == 554  # list failed
        monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt="": "wrong")
        assert (
            cli.main(
                ["nvr", "set", "127.0.0.1", "--port", port, "--user", "admin", "--channels", "1-4"]
            )
            == 2
        )
        assert "Wrong NVR login" in capsys.readouterr().out
        assert isapi.failed == 1  # tried once, never again
    finally:
        server.shutdown()


def test_hello_names_the_paired_box_and_its_daybook():
    agent, _clock = _sim_agent()

    class Client:
        base_url = "http://127.0.0.1:28000"

    agent.client = Client()
    agent.agent_info = {"id": 4, "name": "Asosiy qutisi", "branch": {"id": 1, "name": "Asosiy"}}
    hello = agent.hello()
    assert hello["agent"] == {
        "id": 4,
        "name": "Asosiy qutisi",
        "branch": {"id": 1, "name": "Asosiy"},
    }
    assert hello["server"] == "http://127.0.0.1:28000"


def _sim_agent():
    clock = FakeClock(T0 + 30)
    defaults = {
        key: CameraConfig(name=s["name"], role=s["role"], enabled=True, zones=s["zones"])
        for key, s in suggest_zones().items()
    }
    agent = Agent(
        clock=clock,
        sources=make_sim_sources("demo", 1, clock, threaded=False, start=T0),
        detector_for=lambda _s: SimDetector(),
        defaults=defaults,
        max_live_fps=12,
    )
    return agent, clock


def test_a_watched_source_converts_a_little_above_the_streams_rate():
    agent, _clock = _sim_agent()

    class Capture:
        want_fps = 8.0

    agent.cams["sim:counter"].source = Capture()
    sid = agent.hub.subscribe(["sim:counter"], 12)
    assert agent.cams["sim:counter"].source.want_fps == pytest.approx(15.6)
    agent.hub.unsubscribe(sid)
    assert agent.cams["sim:counter"].source.want_fps == 8.0


def test_a_channel_that_is_back_wakes_its_nvrs_other_channels():
    from koz_agent.sources import NVR_RECONNECT_S

    sub = live_url("127.0.0.1", 1, "admin", "pw", port=8554)
    group = [NvrSource(f"nvr:{i}", f"K{i}", sub, i) for i in range(1, 4)]
    for source in group:
        source.siblings = group
    assert max(group[0].reconnect_s) == max(NVR_RECONNECT_S) == 15
    group[1].error = "cannot open the stream"  # waiting out its pause
    group[0]._reopened()
    assert group[1]._wake.is_set() and not group[2]._wake.is_set()  # healthy ones are left alone
    started = time.monotonic()
    assert group[1]._pause(5.0) is False and time.monotonic() - started < 0.5
    assert not group[1]._wake.is_set()
