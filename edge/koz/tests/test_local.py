"""The same-PC live view (contract §12): origins, framing, the shared JPEGs, faster analysis while
watched, the day's heat layer, head blur on live pictures, the sim wall and the endpoints."""

from __future__ import annotations

import json
import struct
import threading
import time
import urllib.error
import urllib.request

import numpy as np
import pytest

from koz_agent.agent import Agent, CameraConfig
from koz_agent.analysis import Person
from koz_agent.annotate import outgoing
from koz_agent.clock import FakeClock
from koz_agent.detectors import SimDetector
from koz_agent.heat import Heatmaps
from koz_agent.local import (
    LiveHub,
    LiveState,
    origin_allowed,
    pack,
    parse_stream_query,
    unpack,
)
from koz_agent.scene import MAX_SIM_CAMERAS, sim_camera, sim_cameras, suggest_zones
from koz_agent.sources import make_sim_sources
from koz_agent.status import StatusServer
from koz_agent.zones import ZoneSet

from .conftest import T0

# --- §12.1 origins ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("origin", "server", "allowed"),
    [
        (None, None, True),  # curl, the status page itself
        ("http://127.0.0.1:28000", None, True),
        ("http://127.0.0.1", None, True),
        ("http://localhost:28174", None, True),
        ("http://LOCALHOST:5173", None, True),
        ("https://daybook.example", "https://daybook.example", True),
        ("https://daybook.example", "https://daybook.example:443", True),
        ("https://daybook.example:8443", "https://daybook.example", False),
        ("http://daybook.example", "https://daybook.example", False),
        ("https://evil.example", "https://daybook.example", False),
        ("https://127.0.0.1:28000", None, False),  # only http for loopback
        ("http://127.0.0.2:28000", None, False),
        ("http://[::1]:28000", None, False),
        ("http://192.168.0.142:28000", None, False),
        ("null", None, False),
        ("", None, False),
        ("file://", None, False),
        ("http://127.0.0.1:notaport", None, False),
    ],
)
def test_origin_rules(origin, server, allowed):
    assert origin_allowed(origin, server) is allowed


# --- §12.2 framing and the query -------------------------------------------------------------


def test_pack_and_unpack_round_trip_across_chunk_boundaries():
    meta = {"key": "nvr:3", "seq": 1, "people": [{"track": 17}]}
    a = pack(meta, b"\xff\xd8jpeg\xff\xd9")
    b = pack({"ping": True, "at": "2026-11-30T09:12:01.250Z"})
    assert struct.unpack(">I", a[:4])[0] == len(json.dumps(meta, separators=(",", ":")))
    data = a + b
    got, rest = [], b""
    for i in range(0, len(data), 7):  # a stream arrives in arbitrary pieces
        msgs, rest = unpack(rest + data[i : i + 7])
        got += msgs
    assert rest == b""
    assert got[0] == (meta, b"\xff\xd8jpeg\xff\xd9")
    assert got[1] == ({"ping": True, "at": "2026-11-30T09:12:01.250Z"}, b"")


def test_stream_query_is_clamped_and_filtered():
    known = {"nvr:1", "nvr:3", "sim:door"}
    keys, fps, width = parse_stream_query("keys=nvr:1,nvr:9,nvr:3,nvr:1&fps=40&width=99999", known)
    assert keys == ["nvr:1", "nvr:3"] and fps == 15 and width == 1280
    assert parse_stream_query("", known) == ([], 8.0, 640)
    assert parse_stream_query("keys=sim:door&fps=x&width=y", known) == (["sim:door"], 8.0, 640)
    assert parse_stream_query("fps=0.2&width=10", known)[1:] == (1.0, 320)
    many = {f"nvr:{i}" for i in range(1, 41)}
    keys, _fps, _w = parse_stream_query("keys=" + ",".join(f"nvr:{i}" for i in range(1, 41)), many)
    assert len(keys) == 32


# --- shared JPEGs and blur -------------------------------------------------------------------


def _person(box=(0.4, 0.2, 0.6, 0.9)) -> Person:
    foot = ((box[0] + box[2]) / 2, box[3])
    return Person(1, box, foot, "customer", None, in_queue=False, in_staff=False, wait_s=None)


def test_outgoing_blurs_heads_without_touching_the_original():
    rng = np.random.default_rng(3)
    image = rng.integers(0, 255, (360, 640, 3), dtype=np.uint8)
    original = image.copy()
    out = outgoing(image, ZoneSet(), [_person()], privacy_blur=True)
    assert np.array_equal(image, original)  # the analysed frame stays as it was
    head = (slice(int(0.2 * 360) + 2, int(0.3 * 360)), slice(int(0.45 * 640), int(0.55 * 640)))
    assert not np.array_equal(out[head], original[head])
    legs = (slice(int(0.7 * 360), int(0.85 * 360)), slice(int(0.45 * 640), int(0.55 * 640)))
    assert np.array_equal(out[legs], original[legs])
    assert outgoing(image, ZoneSet(), [_person()], privacy_blur=False) is image


def test_hub_encodes_each_frame_once_per_width_and_counts_streams():
    changes = []
    hub = LiveHub(on_change=lambda: changes.append(1))
    image = np.full((540, 960, 3), 120, np.uint8)

    def state(seq):
        return LiveState(seq=seq, image=image, analysed=True, meta={"key": "k", "seq": seq})

    first = hub.message("k", 640, state(5))
    again = hub.message("k", 640, state(5))
    wide = hub.message("k", 1280, state(5))
    assert first is again and hub.encoded == 2
    ((meta, jpeg),) = unpack(first[1])[0]
    assert (meta["w"], meta["h"]) == (640, 360) and jpeg[:2] == b"\xff\xd8"
    assert unpack(wide[1])[0][0][0]["w"] == 960  # never upscaled
    assert hub.message("k", 640, state(6))[0] != first[0] and hub.encoded == 3
    a = hub.subscribe(["k", "j"], 8)
    b = hub.subscribe(["k"], 12)
    assert hub.wanted_fps() == {"k": 12.0, "j": 8.0} and hub.streams == 2
    hub.unsubscribe(b)
    hub.unsubscribe(b)  # twice is harmless
    assert hub.wanted_fps() == {"k": 8.0, "j": 8.0} and len(changes) == 3
    hub.unsubscribe(a)
    assert hub.wanted_fps() == {}


# --- §12.3 the heat layer --------------------------------------------------------------------


def test_heatmap_counts_feet_on_the_grid_and_starts_again_at_midnight():
    heat = Heatmaps(gw=4, gh=2)
    noon = time.mktime((2026, 11, 30, 12, 0, 0, 0, 0, -1))
    heat.add("k", [(0.0, 0.0), (0.99, 0.99), (0.99, 0.99), (1.5, -1)], noon)
    got = heat.get("k", noon + 60)
    assert got["cells"] == [1, 0, 0, 1, 0, 0, 0, 2] and got["max"] == 2
    assert got["since"].startswith("2026-11-30T00:00:00")
    tomorrow = time.mktime((2026, 12, 1, 0, 0, 30, 0, 0, -1))
    assert heat.get("k", tomorrow)["max"] == 0
    assert heat.get("other", noon)["cells"] == [0] * 8


# --- the sim wall ----------------------------------------------------------------------------


def test_sim_wall_keys_names_roles_and_zones():
    cams = sim_cameras(24)
    assert [c.key for c in cams[:4]] == ["sim:counter", "sim:door", "sim:cam-03", "sim:cam-04"]
    assert cams[23].key == "sim:cam-24" and cams[23].name == "Kirish 12"
    assert {c.role for c in cams} == {"counter", "entrance"}
    assert sim_cameras(2) == cams[:2] and len(sim_cameras(999)) == MAX_SIM_CAMERAS
    zones = suggest_zones(24)
    assert len(zones) == 24 and zones["sim:cam-03"]["zones"] == zones["sim:counter"]["zones"]
    assert sim_camera("sim:cam-24").view == "door" and sim_camera("nvr:1") is None
    clock = FakeClock(T0 + 100)
    sources = make_sim_sources("demo", 1, clock, threaded=False, start=T0, count=6)
    frames = [s.latest() for s in sources]
    assert all(f is not None and f.image.shape == (540, 960, 3) for f in frames)
    # further pharmacies are other worlds: not the same picture as the first
    assert not np.array_equal(frames[0].image, frames[2].image)


# --- the agent: live state, faster analysis while watched ------------------------------------


def _agent(count=2, **kwargs) -> tuple[Agent, FakeClock]:
    clock = FakeClock(T0 + 30)
    defaults = {
        key: CameraConfig(name=s["name"], role=s["role"], enabled=True, zones=s["zones"])
        for key, s in suggest_zones(count).items()
    }
    agent = Agent(
        clock=clock,
        sources=make_sim_sources("demo", 1, clock, threaded=False, start=T0, count=count),
        detector_for=lambda _s: SimDetector(),
        defaults=defaults,
        **kwargs,
    )
    return agent, clock


def test_live_state_is_the_analysed_frame_with_age_and_score():
    agent, clock = _agent()
    raw = agent.live_state("sim:counter")
    assert raw is not None and raw.analysed is False and raw.meta["people"] == []
    for _ in range(30):
        clock.advance(0.5)
        agent.tick()
    state = agent.live_state("sim:counter")
    assert state.analysed and state.meta["people"]
    person = state.meta["people"][0]
    assert {"track", "box", "role", "zone", "age_s", "score"} <= set(person)
    assert person["age_s"] >= 1 and state.meta["seq"] == agent.cams["sim:counter"].frame.seq
    assert agent.heatmap("sim:counter")["max"] > 0 and agent.heatmap("nvr:9") is None
    hello = agent.hello()
    assert hello["agent"] is None and hello["server"] is None and len(hello["cameras"]) == 2
    assert {"key", "name", "online", "enabled", "w", "h", "fps"} == set(hello["cameras"][0])


def test_a_watched_camera_is_analysed_at_the_stream_rate_within_the_caps():
    agent, _clock = _agent(max_inferences_per_s=100, max_live_fps=10)
    fps = lambda: dict(agent.scheduler._fps)  # noqa: E731
    assert fps() == {"sim:counter": 2.0, "sim:door": 2.0}
    sid = agent.hub.subscribe(["sim:counter"], 8)
    assert fps() == {"sim:counter": 8.0, "sim:door": 2.0}
    fast = agent.hub.subscribe(["sim:counter", "sim:door"], 15)
    assert fps() == {"sim:counter": 10.0, "sim:door": 10.0}  # capped by max_live_fps
    agent.hub.unsubscribe(fast)
    agent.hub.unsubscribe(sid)
    assert fps() == {"sim:counter": 2.0, "sim:door": 2.0}


def test_workers_never_analyse_one_camera_twice_at_once():
    agent, clock = _agent(count=6, max_inferences_per_s=1000, max_live_fps=15, workers=3)
    agent.hub.subscribe([k for k in agent.cams], 15)
    inside: set[str] = set()
    clash: list[str] = []
    seqs: dict[str, list[int]] = {}

    original = agent._analyse

    def guarded(cam, now):
        if cam.key in inside:
            clash.append(cam.key)
        inside.add(cam.key)
        try:
            frame = cam.source.latest()
            seqs.setdefault(cam.key, []).append(frame.seq)
            time.sleep(0.002)
            original(cam, now)
        finally:
            inside.discard(cam.key)

    agent._analyse = guarded
    threads = [threading.Thread(target=agent.analysis_worker, daemon=True) for _ in range(3)]
    for t in threads:
        t.start()
    for _ in range(40):
        clock.advance(0.1)
        time.sleep(0.01)
    agent._stop.set()
    for t in threads:
        t.join(timeout=5)
    assert not clash
    assert len(seqs) == 6
    for key, values in seqs.items():
        assert values == sorted(values), key  # frames stay in order per camera


# --- the endpoints ---------------------------------------------------------------------------


@pytest.fixture
def box():
    agent, clock = _agent(max_inferences_per_s=100, max_live_fps=10)
    for _ in range(20):
        clock.advance(0.5)
        agent.tick()
    server = StatusServer(agent, port=0)
    port = server.start()
    yield f"http://127.0.0.1:{port}", agent
    server.stop()


def _get(url, headers=None, method="GET"):
    request = urllib.request.Request(url, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def test_hello_and_heatmap_follow_the_origin_rules(box):
    base, _agent = box
    code, headers, body = _get(base + "/local/hello", {"Origin": "http://127.0.0.1:28000"})
    assert code == 200 and headers["Access-Control-Allow-Origin"] == "http://127.0.0.1:28000"
    assert headers["Vary"] == "Origin" and json.loads(body)["cameras"][0]["key"] == "sim:counter"
    assert _get(base + "/local/hello", {"Origin": "https://evil.example"})[0] == 403
    assert _get(base + "/local/hello", {"Host": "evil.example"})[0] == 403
    code, headers, _b = _get(base + "/local/hello")
    assert code == 200 and "Access-Control-Allow-Origin" not in headers
    code, _h, body = _get(base + "/local/heatmap?key=sim:counter")
    heat = json.loads(body)
    assert code == 200 and (heat["gw"], heat["gh"]) == (48, 27) and len(heat["cells"]) == 48 * 27
    assert _get(base + "/local/heatmap?key=nvr:9")[0] == 404
    code, headers, _b = _get(
        base + "/local/stream",
        {"Origin": "http://localhost:28174", "Access-Control-Request-Method": "GET"},
        method="OPTIONS",
    )
    assert code == 204 and headers["Access-Control-Allow-Private-Network"] == "true"
    assert _get(base + "/local/stream", {"Origin": "https://evil.example"}, "OPTIONS")[0] == 403


def test_stream_sends_framed_frames_then_pings(box):
    base, agent = box
    request = urllib.request.Request(
        base + "/local/stream?keys=sim:counter,sim:door&fps=8&width=480",
        headers={"Origin": "http://127.0.0.1:28174"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        assert response.headers["Content-Type"] == "application/octet-stream"
        assert response.headers["Access-Control-Allow-Origin"] == "http://127.0.0.1:28174"
        data, msgs = b"", []
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and not any(m.get("ping") for m, _j in msgs):
            data += response.read1(65536)
            got, data = unpack(data)
            msgs += got
    frames = [(m, j) for m, j in msgs if not m.get("ping")]
    assert {m["key"] for m, _j in frames} == {"sim:counter", "sim:door"}
    meta, jpeg = frames[0]
    assert meta["w"] == 480 and meta["analysed"] and jpeg[:2] == b"\xff\xd8"
    # the fake clock stands still: no new frames, so a ping follows within 2 s
    assert any(m.get("ping") for m, _j in msgs)
    assert agent.hub.streams == 0 or agent.hub.streams == 1  # closing is noticed on next write
