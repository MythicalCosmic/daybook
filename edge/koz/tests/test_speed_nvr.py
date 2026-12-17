"""The detector pool and plan (§12.4: CUDA, DirectML, the CPU, and the models chosen for this PC
and its cameras), the hardware report, predicted frames (§12.2 ``predict=1``), and the NVR path
at 24 channels: the RTSP port, typed channel lists, HTTPS redirects, the main-stream fallback and
the fake NVR of devtools/."""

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
from koz_agent.detectors import (
    DetectorError,
    DetectorPool,
    SimDetector,
    YoloxDetector,
    choose_models,
    plan_detectors,
)
from koz_agent.frames import Detection
from koz_agent.hardware import Gpu, Hardware, detect, plan_lines
from koz_agent.model import ModelError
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
    monkeypatch.setattr(detectors, "gpu_name", lambda engine, device_id=0: None)
    monkeypatch.setattr(detectors, "dml_adapters", lambda: [])

    def plan(cuda: bool, dml: bool = False, **kwargs):
        monkeypatch.setattr(detectors, "cuda_available", lambda: cuda)
        monkeypatch.setattr(detectors, "dml_available", lambda: dml)
        return plan_detectors(lambda name: name, **kwargs)

    return rates, plan


def test_plan_on_the_cpu_is_one_quiet_tiny(fake_plan):
    _rates, plan = fake_plan
    got = plan(False)
    assert got.pool.size == 1 and got.pool.device == "cpu" and got.budget == 6.0
    assert got.note == "YOLOX-tiny on the CPU" and got.engine == "cpu" and got.rates() == {}
    for insisted in ("cuda", "dml"):
        with pytest.raises(DetectorError, match=r"no (CUDA|DirectML) provider"):
            plan(False, device=insisted)


def test_choose_models_takes_the_most_accurate_model_that_keeps_up():
    # An RTX 3050 at full clocks, 25 cameras at 2/s: YOLOX-s keeps up (65 × 0.8 = 52 ≥ 50).
    assert choose_models({"tiny": 176, "s": 65, "m": 34}, 50) == ("s", "m")
    # An integrated GPU, the same cameras: nothing keeps up, tiny it is, s at the counters.
    assert choose_models({"tiny": 40, "s": 12, "m": 6}, 50) == ("tiny", "s")
    assert choose_models({"tiny": 40, "s": 12, "m": 6}, 8) == ("s", "m")  # 4 cameras
    assert choose_models({"tiny": 40, "s": 12, "m": 9}, 6) == ("m", None)  # m covers it all
    assert choose_models({"tiny": 40, "s": 5, "m": 3}, 50) == ("tiny", None)  # too slow to help
    assert choose_models({"tiny": 40, "m": 9}, 50) == ("tiny", "m")  # s missing: the next loaded
    with pytest.raises(ValueError):
        choose_models({}, 6)


def test_plan_knows_the_pc_and_the_cameras(fake_plan):
    rates, plan = fake_plan
    rates.update({"cuda-tiny": 176.0, "cuda-s": 65.0, "cuda-m": 34.0, "cpu-tiny": 18.0})
    wall = plan(True, cameras=25)
    assert wall.note == "YOLOX-s on CUDA, YOLOX-m for the counters" and wall.budget == 52.0
    assert wall.pool.full_name == "yolox-s" and wall.precise.full_name == "yolox-m"
    assert wall.precise_cost == pytest.approx(65 / 34) and wall.need == 50.0
    assert wall.engine == "cuda" and wall.rates() == {"tiny": 176.0, "s": 65.0, "m": 34.0}
    few = plan(True, cameras=4)  # 8 analyses a second: YOLOX-m on every camera (34 × 0.8)
    assert few.note == "YOLOX-m on CUDA" and few.precise is None and few.budget == 27.0
    rates.update({"cuda-tiny": 40.0, "cuda-s": 12.0, "cuda-m": 6.0})  # an integrated GPU
    weak = plan(True, cameras=25)
    assert weak.note == "YOLOX-tiny on CUDA, YOLOX-s for the counters" and weak.budget == 32.0
    assert weak.precise_cost == pytest.approx(40 / 12)
    helped = plan(True, cameras=25, cpu_helpers=1)
    assert helped.pool.size == 2 and [d.device for d in helped.pool.detectors] == ["cuda", "cpu"]
    assert helped.budget == round((40 + 18) * 0.8)
    assert plan(True, cameras=25, measure=False).note == "YOLOX-tiny on CUDA"  # nothing to compare


def test_the_cpu_is_measured_and_chooses_with_60_percent_of_its_rates(fake_plan):
    """0.4 (§12.4): a 4-core laptop CPU (tiny about 30 a second, s about 11) with 5 enabled
    cameras runs YOLOX-tiny, YOLOX-s at the counters; its budget is 60 % of tiny's rate."""
    rates, plan = fake_plan
    rates.update({"cpu-tiny": 30.0, "cpu-s": 11.0})
    five = plan(False, cameras=5)
    assert five.note == "YOLOX-tiny on the CPU, YOLOX-s for the counters"
    assert five.budget == 18.0 and five.headroom == 0.6 and five.need == 10.0
    assert five.precise_cost == pytest.approx(30 / 11)
    two = plan(False, cameras=2)  # 6 a second: YOLOX-s keeps up on its own (11 × 0.6 = 6.6)
    assert two.note == "YOLOX-s on the CPU" and two.budget == 7.0 and two.precise is None
    rates.update({"cpu-tiny": 5.0})  # a slow PC: never under 4 a second
    assert plan(False, cameras=5).budget == 4.0
    rates.clear()  # the measurement failed: the quiet 6 a second of 0.3
    quiet = plan(False, cameras=5)
    assert quiet.budget == 6.0 and quiet.rates() == {} and quiet.note == "YOLOX-tiny on the CPU"


def test_the_models_are_chosen_again_when_the_enabled_cameras_change(fake_plan):
    rates, plan = fake_plan
    rates.update({"cuda-tiny": 40.0, "cuda-s": 12.0, "cuda-m": 6.0})  # an integrated GPU
    wall = plan(True, cameras=25)
    assert (wall.main, wall.precise_name) == ("tiny", "s") and set(wall.loaded) == {"tiny", "s"}
    assert detectors.replan(wall, 25) is wall
    few = detectors.replan(wall, 4)  # 8 a second: YOLOX-s everywhere, YOLOX-m at the counters
    assert few.note == "YOLOX-s on CUDA, YOLOX-m for the counters" and few.cameras == 4
    assert few.pool.detectors[0] is wall.precise.detectors[0]  # the s session kept, m loaded
    assert few.budget == round(12 * 0.8) and few.precise_cost == pytest.approx(12 / 6)
    back = detectors.replan(few, 24)
    assert back.note == "YOLOX-tiny on CUDA, YOLOX-s for the counters" and back.need == 48
    fixed = plan(True, model="s", cameras=25)
    assert detectors.replan(fixed, 4).note == fixed.note  # asked for s: s it stays
    replanner = detectors.Replanner(wall, after_s=30)
    assert replanner.tick(0.0, 25) is None and replanner.tick(1.0, 4) is None
    assert replanner.tick(20.0, 5) is None  # changed again: the 30 s start over
    assert replanner.tick(49.0, 5) is None
    again = replanner.tick(51.0, 5)
    assert again is not None and again.cameras == 5 and replanner.tick(52.0, 5) is None


def test_the_agent_takes_a_new_plan_for_its_next_analyses():
    clock = FakeClock(T0)
    old, new, counters = SimDetector(), SimDetector(), SimDetector()
    sources = make_sim_sources("demo", 1, clock, threaded=False, start=T0)
    agent = Agent(clock=clock, sources=sources, detector_for=lambda _s: old)
    assert agent.config_known is False and agent.planned_cameras() == 2  # it can't tell yet
    agent.apply_config({"cameras": [{"key": "sim:counter", "enabled": True, "role": "counter"}]})
    assert agent.config_known and agent.planned_cameras() == 1
    agent.set_detectors(lambda _s: new, budget=9.0, workers=3, name="yolox-s")
    assert agent.cams["sim:door"].detector is new and agent.scheduler.max_per_s == 9.0
    assert agent.workers == 3 and agent.detector_name == "yolox-s"
    assert agent.cams["sim:counter"].detector is new  # a scene camera never takes the precise
    agent.set_detectors(lambda _s: new, precise=counters, precise_cost=2.0)
    assert agent.precise_cost == 2.0 and agent.precise_detector is counters


def test_plan_goes_on_without_yolox_m_when_its_file_cannot_be_had(fake_plan, monkeypatch):
    rates, _plan = fake_plan
    rates.update({"cuda-tiny": 400.0, "cuda-s": 220.0, "cuda-m": 120.0})
    monkeypatch.setattr(detectors, "cuda_available", lambda: True)
    monkeypatch.setattr(detectors, "dml_available", lambda: False)

    def model_for(name):
        if name == "m":
            raise ModelError("the model is missing: yolox_m.onnx")
        return name

    got = plan_detectors(model_for, cameras=24)
    assert got.note == "YOLOX-s on CUDA" and got.precise is None and got.budget == 176.0
    assert "cuda-m" not in got.measured


def test_plan_modes_tiny_s_and_max_stay_as_asked(fake_plan):
    rates, plan = fake_plan
    rates.update({"cuda-tiny": 176.0, "cuda-s": 65.0, "cuda-m": 34.0, "cpu-tiny": 18.0})
    assert plan(True, model="s", cameras=4).note == "YOLOX-s on CUDA"
    assert plan(True, model="tiny", cameras=4).precise is None  # asked for tiny alone
    got = plan(True, model="max", cameras=24)
    assert got.note == "YOLOX-s on CUDA, YOLOX-m for the counters" and got.budget == 52.0
    assert got.pool.full_name == "yolox-s" and got.precise.full_name == "yolox-m"
    assert got.precise_cost == pytest.approx(65 / 34)
    rates.update({"cuda-m": 4.0})  # too slow: YOLOX-s on the counters too
    assert plan(True, model="max").note == "YOLOX-s on CUDA"
    on_cpu = plan(False, model="max")  # no GPU: the CPU keeps its quiet tiny
    assert on_cpu.note == "YOLOX-tiny on the CPU" and on_cpu.precise is None
    cpu = plan(True, device="cpu", cameras=24)  # measured on the CPU too since 0.4: 60 %
    assert cpu.pool.device == "cpu" and cpu.precise is None and cpu.budget == round(18 * 0.6)


def test_plan_falls_back_to_the_cpu_when_the_gpu_fails(fake_plan, monkeypatch):
    rates, plan = fake_plan
    rates.update({"cpu-tiny": 18.0, "dml-tiny": 90.0, "dml-s": 30.0})

    class Broken(FakeYolox):
        def __init__(self, path, *, device="cpu", **kw):
            if device in broken:
                raise DetectorError(f"the {device} provider did not start: No hardware adapters")
            super().__init__(path, device=device, **kw)

    broken = {"cuda", "dml"}
    monkeypatch.setattr(detectors, "YoloxDetector", Broken)
    got = plan(True, dml=True)
    assert got.pool.device == "cpu" and got.engine == "cpu"
    assert [t.split(" failed")[0] for t in got.tried] == ["CUDA", "DirectML"]
    with pytest.raises(DetectorError):
        plan(True, device="cuda")
    with pytest.raises(DetectorError):
        plan(True, dml=True, device="dml")
    broken.discard("dml")  # CUDA broken, DirectML fine: CUDA first, then DirectML
    via_dml = plan(True, dml=True, cameras=24)
    assert via_dml.engine == "dml" and via_dml.note.startswith("YOLOX-tiny on DirectML")
    rates.update({"dml-tiny": 3.0})  # a GPU slower than the CPU's quiet budget: the CPU
    slow = plan(False, dml=True, cameras=24)
    assert slow.engine == "cpu" and "DirectML too slow" in slow.tried[0]


def test_directml_measures_both_adapters_and_keeps_the_faster(fake_plan, monkeypatch):
    rates, plan = fake_plan
    names = {0: "Intel(R) Iris(R) Xe Graphics", 1: "NVIDIA GeForce MX450"}
    speed = {0: 1.0, 1: 2.5}  # the discrete GPU is 2.5 times faster

    class Adapter(FakeYolox):
        def __init__(self, path, *, device="cpu", device_id=0, **kw):
            super().__init__(path, device=device, **kw)
            self.device_id = device_id

    monkeypatch.setattr(detectors, "YoloxDetector", Adapter)
    monkeypatch.setattr(
        detectors,
        "_rate",
        lambda d, seconds=1.0: rates[f"{d.device}-{d.path}"] * speed[d.device_id],
    )
    adapters = [Gpu(name, index=index) for index, name in names.items()]
    monkeypatch.setattr(detectors, "dml_adapters", lambda: adapters)
    monkeypatch.setattr(detectors, "gpu_name", lambda engine, device_id=0: names[device_id])
    rates.update({"dml-tiny": 40.0, "dml-s": 12.0, "dml-m": 6.0})
    got = plan(False, dml=True, cameras=25)  # on adapter 1: tiny 100, s 30, m 15
    assert got.engine == "dml" and got.device_id == 1 and got.adapter == "NVIDIA GeForce MX450"
    assert got.note == "YOLOX-tiny on DirectML, YOLOX-s for the counters"
    assert [d.device_id for d in got.pool.detectors + got.precise.detectors] == [1, 1]
    speed.update({0: 3.0})  # the integrated one faster after all
    assert plan(False, dml=True, cameras=25).device_id == 0


def test_a_gpu_failing_while_running_hands_the_detector_to_the_cpu(monkeypatch, caplog):
    class Session:
        def __init__(self, fail: bool) -> None:
            self.fail = fail

        def run(self, _names, _feed):
            if self.fail:
                raise RuntimeError("DXGI_ERROR_DEVICE_REMOVED")
            return [np.zeros((1, 3549, 85), np.float32)]

    detector = YoloxDetector.__new__(YoloxDetector)
    detector.__dict__.update(
        session=Session(fail=True),
        device="dml",
        failed_gpu=None,
        _switch=threading.Lock(),
        _next_run=0.0,
        label="YOLOX-tiny",
        input_name="images",
        size=(416, 416),
        score_threshold=0.35,
        nms_threshold=0.45,
        legacy_norm=False,
        last_ms=0.0,
    )
    monkeypatch.setattr(detector, "_session", lambda _ort, device: Session(fail=False))
    image = np.zeros((360, 640, 3), np.uint8)
    with caplog.at_level("ERROR"):
        assert detector.detect_image(image) == []
    assert detector.device == "cpu" and "DEVICE_REMOVED" in detector.failed_gpu
    assert "runs on the CPU from now on" in caplog.text
    slept = []
    monkeypatch.setattr(detectors.time, "sleep", slept.append)
    detector.detect_image(image)  # the CPU now, held to FALLBACK_RATE a second
    detector.detect_image(image)
    assert len(slept) == 1 and 0 < slept[0] <= 1 / detectors.FALLBACK_RATE


def test_the_report_says_what_the_pc_has_and_what_was_chosen(fake_plan):
    rates, plan = fake_plan
    rates.update({"cuda-tiny": 40.0, "cuda-s": 12.0, "cuda-m": 6.0})
    pc = Hardware(
        "11th Gen Intel(R) Core(TM) i5-1135G7 @ 2.40GHz",
        4,
        8,
        11.8,
        (Gpu("Intel(R) Iris(R) Xe Graphics", 0, 128, 0x8086), Gpu("Basic", 1, 0, 0x1414, True)),
        "Windows 11",
    )
    assert pc.lines() == [
        "PC: 11th Gen Intel(R) Core(TM) i5-1135G7 @ 2.40GHz, 4 cores / 8 threads, 11.8 GB RAM, "
        "Windows 11",
        "Graphics: Intel(R) Iris(R) Xe Graphics (adapter 0, shares the RAM)",  # not the renderer
    ]
    assert pc.gpu_names == ["Intel(R) Iris(R) Xe Graphics"] and pc.as_json()["ram_gb"] == 11.8
    assert pc.adapter("dml", 0) == "Intel(R) Iris(R) Xe Graphics" and pc.adapter("cuda") is None
    got = plan(True, cameras=25)
    assert plan_lines(got) == [
        "Engine: CUDA",
        "Measured: YOLOX-tiny 40/s, YOLOX-s 12/s, YOLOX-m 6/s (pictures a second, one at a time, "
        "on CUDA)",
        "Models: YOLOX-tiny on every camera, YOLOX-s at the counters (25 cameras × 2/s need 50)",
        "Analyses a second for all cameras: 32",
    ]
    assert plan_lines(plan(False), budget=10)[-1] == "Analyses a second for all cameras: 10"


def test_onnx_runtime_reasons_are_shown_without_its_build_paths():
    said = (
        "*************** EP Error ***************\n"
        "EP Error E:\\_work\\1\\s\\onnxruntime\\core\\providers\\dml\\dml_provider_factory.cc(520)"
        "\\onnxruntime_pybind11_state.pyd!00007FFD4E3A1234: (caller: 00007FFD4E39F8A1) "
        "Exception(1) tid(1f4) 887A0004 The specified device interface or feature level is not "
        "supported on this system.\r\n when using [('DmlExecutionProvider', {'device_id': 0}), "
        "'CPUExecutionProvider']\nFalling back to ['CPUExecutionProvider'] and retrying.\n"
        "****************************************\n"
    )
    assert detectors.ort_reason(said) == (
        "The specified device interface or feature level is not supported on this system. "
        "(0x887A0004)"
    )
    plain = (
        "EP Error D:\\a\\_work\\1\\s\\onnxruntime\\core\\providers\\dml\\dml_provider_factory.cc"
        "(311)\\onnxruntime_pybind11_state.pyd!00007FF8: No hardware adapters available when "
        "using ['DmlExecutionProvider', 'CPUExecutionProvider']"
    )
    assert detectors.ort_reason(plain) == "No hardware adapters available"
    renderer = Gpu("Microsoft Basic Render Driver", 0, 0, 0x1414, True)
    server = Hardware("AMD EPYC 7763", 2, 4, 16.0, (renderer, renderer), "Windows 2025Server")
    assert server.lines()[1] == "Graphics: Microsoft Basic Render Driver (software, not a GPU) ×2"
    assert server.gpu_names == [] and server.adapter("dml", 0) is None


def test_this_pc_is_probed_without_failing():
    pc = detect()
    assert pc.cpu and pc.threads and pc.lines()[0].startswith("PC: ")
    assert all(isinstance(gpu, Gpu) for gpu in pc.gpus)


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


def test_a_camera_sent_only_in_sd_is_decoded_at_the_sd_rate():
    agent, _clock = _sim_agent()

    class Capture:
        want_fps = 8.0

    class Video:
        fps = 8.0  # only sd is asked for

    agent.cams["sim:counter"].source = Capture()
    agent.video["sim:counter"] = Video()
    agent._apply_rules()
    assert agent.cams["sim:counter"].source.want_fps == pytest.approx(9.0)
    Video.fps = 15.0  # hd too
    agent._apply_rules()
    assert agent.cams["sim:counter"].source.want_fps == pytest.approx(16.0)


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
