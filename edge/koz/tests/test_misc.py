"""The inference budget, secrets, settings and the local status page."""

import itertools
import json
import os
import sys
import urllib.request
from collections import Counter

import pytest

from koz_agent.agent import (
    PRECISE_MAX,
    PRECISE_MAX_FPS,
    SNAPSHOT_RETRY_S,
    SNAPSHOT_SOON_S,
    Agent,
    CameraConfig,
)
from koz_agent.clock import FakeClock
from koz_agent.detectors import SimDetector
from koz_agent.scene import suggest_zones
from koz_agent.scheduler import InferenceScheduler
from koz_agent.secretstore import SecretStore
from koz_agent.settings import NvrSettings, Settings
from koz_agent.sources import Source, make_sim_sources
from koz_agent.status import StatusServer

from .conftest import T0


def drive(scheduler, seconds, step=0.05, ready=lambda _k: True):
    picks = []
    t = 0.0
    while t < seconds:
        key = scheduler.next(t, ready)
        if key:
            picks.append((round(t, 2), key))
        t += step
    return picks


def test_each_camera_at_its_analysis_fps():
    scheduler = InferenceScheduler(max_per_s=6)
    scheduler.set_cameras({"a": 2, "b": 2})
    picks = drive(scheduler, 10)
    counts = Counter(k for _t, k in picks)
    assert 19 <= counts["a"] <= 21 and 19 <= counts["b"] <= 21


def test_the_budget_caps_all_cameras_and_shares_it_fairly():
    scheduler = InferenceScheduler(max_per_s=6)
    scheduler.set_cameras({k: 2 for k in "abcd"})  # 8 wanted, 6 allowed
    picks = drive(scheduler, 20)
    assert len(picks) <= 6 * 20 + 1
    times = [t for t, _k in picks]
    assert min(b - a for a, b in itertools.pairwise(times)) >= 1 / 6 - 1e-6
    counts = Counter(k for _t, k in picks)
    assert max(counts.values()) - min(counts.values()) <= 2


def test_a_short_budget_is_shared_in_proportion_to_each_cameras_rate():
    scheduler = InferenceScheduler(max_per_s=20)
    scheduler.set_cameras({"focus": 12, **{f"tile{i}": 8 for i in range(5)}})  # 52 wanted
    picks = drive(scheduler, 30, step=0.01)
    counts = Counter(k for _t, k in picks)
    tiles = [counts[f"tile{i}"] for i in range(5)]
    assert sum(counts.values()) <= 20 * 30 + 1
    assert max(tiles) - min(tiles) <= 3  # the tiles share fairly
    assert 1.3 <= counts["focus"] / (sum(tiles) / 5) <= 1.7  # 12/8 = 1.5


def test_a_camera_without_a_new_frame_does_not_block_the_others():
    scheduler = InferenceScheduler(max_per_s=6)
    scheduler.set_cameras({"a": 2, "b": 2})
    picks = drive(scheduler, 5, ready=lambda k: k == "b")
    assert {k for _t, k in picks} == {"b"} and len(picks) >= 9


def test_secrets_round_trip_and_stay_unreadable(tmp_path):
    store = SecretStore(tmp_path)
    store.set("token", "koz_supersecret")
    store.set("nvr:192.168.0.250:password", "p@ss")
    assert SecretStore(tmp_path).get("token") == "koz_supersecret"
    assert store.names() == ["nvr:192.168.0.250:password", "token"]
    raw = store.path.read_bytes()
    if sys.platform == "win32":
        assert b"supersecret" not in raw and b"p@ss" not in raw  # DPAPI
    else:
        assert os.stat(store.path).st_mode & 0o777 == 0o600
    store.delete("token")
    assert store.get("token") is None


def test_settings_round_trip(tmp_path):
    path = tmp_path / "agent.json"
    settings = Settings(server="https://daybook.example", nvrs=[NvrSettings(host="192.168.0.250")])
    settings.save(path)
    again = Settings.load(path)
    assert again.server == "https://daybook.example" and again.nvr("192.168.0.250").port == 80
    assert "password" not in path.read_text(encoding="utf-8")


@pytest.fixture
def status_page():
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
    for _ in range(20):
        clock.advance(0.5)
        agent.tick()
    server = StatusServer(agent, port=0)
    port = server.start()
    yield f"http://127.0.0.1:{port}", agent
    server.stop()


def get(url, host=None):
    request = urllib.request.Request(url, headers={"Host": host} if host else {})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def test_status_page_serves_the_page_the_numbers_and_pictures(status_page):
    base, _agent = status_page
    code, headers, body = get(base + "/")
    assert code == 200 and "Ko‘z".encode() in body and b"Kamera tahlili" in body
    assert b"cdn" not in body.lower() and b"https://" not in body
    code, _h, body = get(base + "/api/status")
    status = json.loads(body)
    assert code == 200 and status["server"]["state"] == "unpaired"
    counter = next(c for c in status["cameras"] if c["key"] == "sim:counter")
    assert counter["enabled"] and counter["people"] is not None and counter["fps"] > 0
    code, headers, body = get(base + "/frame/sim:counter.jpg")
    assert code == 200 and headers["Content-Type"] == "image/jpeg" and body[:2] == b"\xff\xd8"
    request = urllib.request.Request(base + "/mjpeg/sim:door")
    with urllib.request.urlopen(request, timeout=10) as response:
        assert response.headers["Content-Type"].startswith("multipart/x-mixed-replace")
        chunk = response.read(4096)
    assert chunk.startswith(b"--kozframe") and b"\xff\xd8" in chunk


def test_status_page_refuses_other_hosts_and_unknown_cameras(status_page):
    base, _agent = status_page
    assert get(base + "/api/status", host="evil.example")[0] == 403
    assert get(base + "/frame/nvr:9.jpg")[0] == 404
    assert get(base + "/mjpeg/nvr:9")[0] == 404


class _EmptyChannel(Source):
    """An NVR channel with no camera behind it: never a picture."""

    kind = "nvr"


def test_a_camera_without_a_picture_is_not_asked_for_one_on_every_tick():
    """An empty NVR channel answers 503 for its picture: the box tries again in a while, not on
    every network tick (each try is a request to the NVR), and soon when one is asked for."""
    clock = FakeClock(T0)
    tries = []

    def nvr_snapshot(_cam):
        tries.append(clock.time())
        raise RuntimeError("the NVR answered HTTP 503")

    agent = Agent(
        clock=clock,
        sources=[_EmptyChannel("nvr:8", "Kamera 8", clock)],
        detector_for=lambda _s: SimDetector(),
        nvr_snapshot=nvr_snapshot,
    )
    for _ in range(590):  # five minutes of network ticks, less a little
        agent._send_snapshots(clock.time())
        clock.advance(0.5)
    gaps = [round(b - a, 1) for a, b in itertools.pairwise(tries)]
    assert gaps[:4] == [2.0, 4.0, 8.0, 16.0]  # soon at first: a camera's first picture is late
    assert set(gaps[4:]) == {SNAPSHOT_RETRY_S} and len(tries) == 13  # then twice a minute
    agent._snapshot_soon("nvr:8", clock.time())  # asked for one (say, to draw zones on)
    clock.advance(SNAPSHOT_SOON_S)
    agent._send_snapshots(clock.time())
    assert len(tries) == 14 and tries[-1] - tries[-2] < SNAPSHOT_RETRY_S


def test_a_costly_camera_takes_more_of_the_budget():
    """A counter camera on the precise model costs 3 here: equal turns, three times the budget."""
    scheduler = InferenceScheduler(max_per_s=6)
    scheduler.set_cameras({"a": 6, "b": 6}, {"b": 3})
    counts = Counter(k for _t, k in drive(scheduler, 10, step=0.01))
    assert abs(counts["a"] - counts["b"]) <= 1
    assert counts["a"] + 3 * counts["b"] == pytest.approx(60, abs=4)


class _Precise:
    name = "precise"
    full_name = "yolox-s"


def test_counter_cameras_get_the_precise_model():
    clock = FakeClock(T0)
    sources = [_EmptyChannel(f"nvr:{i}", f"Kamera {i}", clock) for i in range(1, 7)]
    base, precise = SimDetector(), _Precise()
    agent = Agent(
        clock=clock,
        sources=sources,
        detector_for=lambda _s: base,
        precise_detector=precise,
        precise_cost=3.8,
    )
    queue = [{"id": "q", "kind": "queue", "points": [[0, 0.5], [1, 0.5], [1, 1], [0, 1]]}]
    roles = {1: "counter", 2: "floor", 3: "counter", 4: "floor", 5: "counter", 6: "counter"}
    for i, role in roles.items():
        zones = queue if i == 2 else []
        agent._set_cam_config(
            agent.cams[f"nvr:{i}"], CameraConfig(name="k", role=role, enabled=True, zones=zones), T0
        )
    agent._apply_rules()
    # counters first, by key; a floor camera with a queue zone only when a place is left
    assert agent.precise == {"nvr:1", "nvr:3", "nvr:5"} and len(agent.precise) == PRECISE_MAX
    assert agent.cams["nvr:1"].detector is precise and agent.cams["nvr:2"].detector is base
    assert agent.scheduler._cost["nvr:1"] == 3.8 and agent.scheduler._cost["nvr:2"] == 1.0
    assert agent.scheduler._fps["nvr:1"] <= PRECISE_MAX_FPS
    agent._set_cam_config(
        agent.cams["nvr:3"], CameraConfig(name="k", role="floor", enabled=True, zones=[]), T0
    )
    agent._apply_rules()
    assert agent.precise == {"nvr:1", "nvr:5", "nvr:6"}
    assert agent.cams["nvr:3"].detector is base
    assert agent.status()["cameras"][0]["precise"] is True
    assert agent.status()["precise_detector"] == "yolox-s"


def test_without_a_precise_model_every_camera_keeps_its_own():
    clock = FakeClock(T0)
    sources = [_EmptyChannel("nvr:1", "Kassa", clock)]
    base = SimDetector()
    agent = Agent(clock=clock, sources=sources, detector_for=lambda _s: base)
    agent._set_cam_config(
        agent.cams["nvr:1"], CameraConfig(name="k", role="counter", enabled=True, zones=[]), T0
    )
    agent._apply_rules()
    assert agent.precise == set() and agent.cams["nvr:1"].detector is base
