"""``health`` in every ``live/`` (docs/KOZ.md §14.5): the contract's keys, what the supervisor
said, this PC, the detector plan and the cameras; a pause is sent until a live/ gets its 200."""

from __future__ import annotations

from koz_agent.agent import Agent, CameraConfig
from koz_agent.client import DaybookClient
from koz_agent.clock import FakeClock
from koz_agent.detectors import SimDetector
from koz_agent.devserver import FakeDaybook
from koz_agent.health import Supervision
from koz_agent.sources import make_sim_sources

from .conftest import T0

TOKEN = "koz_" + "h" * 40
KEYS = {
    "up_s",
    "worker_up_s",
    "restarts",
    "last_exit",
    "paused",
    "ram_mb",
    "ram_free_mb",
    "ram_total_mb",
    "cpu_name",
    "threads",
    "engine",
    "adapter",
    "model",
    "precise",
    "measured",
    "budget",
    "analysed",
    "decoding",
    "cameras",
    "os",
    "background",
    "awake",
}
PAUSE = {"from": "2026-12-11T08:36:25Z", "to": "2026-12-11T08:45:52Z"}


def _box(clock, fake=None):
    client = None
    if fake is not None:
        client = DaybookClient(
            "https://daybook.test", TOKEN, clock=clock, transport=fake.transport()
        )
    agent = Agent(
        clock=clock,
        sources=make_sim_sources("demo", 1, clock, threaded=False, start=T0),
        detector_for=lambda _s: SimDetector(),
        client=client,
    )
    agent.cams["sim:counter"].cfg = CameraConfig(enabled=True, role="counter")
    return agent


def test_health_has_the_contracts_keys_and_says_what_it_knows():
    agent = _box(FakeClock(T0))
    agent.supervision = Supervision(
        started=1_000.0,
        restarts=1,
        last_exit={"at": "2026-12-11T08:46:13Z", "why": "crash", "detail": "MemoryError"},
        paused=[PAUSE],
        background=True,
        awake=True,
        supervised=True,
    )
    agent.hardware = {
        "engine": "dml",
        "adapter": "Intel(R) Iris(R) Xe Graphics",
        "model": "yolox-s",
        "precise": "yolox-m",
        "measured": {"dml-tiny": 41.0, "dml-s": 13.12, "cpu-tiny": 18.0},
        "budget": 9.6,
    }
    agent.scheduler.max_per_s = 9.6
    health = agent.health()
    assert set(health) == KEYS
    assert health["restarts"] == 1 and health["last_exit"]["why"] == "crash"
    assert health["paused"] == [PAUSE] and health["up_s"] > 1_000_000
    assert health["background"] is True and health["awake"] is True
    assert (health["engine"], health["model"], health["precise"]) == ("dml", "yolox_s", "yolox_m")
    assert health["measured"] == {"yolox_tiny": 41.0, "yolox_s": 13.1}  # the main engine's
    assert health["adapter"] == "Intel(R) Iris(R) Xe Graphics" and health["budget"] == 9.6
    assert (health["analysed"], health["cameras"], health["decoding"]) == (1, 2, 2)
    for key in ("ram_mb", "ram_free_mb", "ram_total_mb", "threads"):
        assert isinstance(health[key], int) and health[key] > 0, key
    assert health["ram_free_mb"] <= health["ram_total_mb"]
    assert health["cpu_name"] and health["os"]
    assert agent.status()["health"]["restarts"] == 1  # the status page has it too


def test_a_pause_goes_with_every_live_until_one_gets_its_200():
    clock = FakeClock(T0)
    fake = FakeDaybook(clock)
    fake.tokens = {TOKEN}
    agent = _box(clock, fake)
    told = []
    agent.supervision = Supervision(paused=[PAUSE])
    agent.supervision.on_sent = told.append
    fake.down = True
    for _ in range(30):
        clock.advance(0.5)
        agent.tick()
        agent.net_tick()
    assert agent.supervision.paused() == [PAUSE] and told == []  # offline: kept
    fake.down = False
    while not fake.lives:
        clock.advance(0.5)
        agent.tick()
        agent.net_tick()
    sent = fake.lives[0]["payload"]["agent"]["health"]
    assert sent["paused"] == [PAUSE] and set(sent) == KEYS
    assert agent.supervision.paused() == [] and told == [[PAUSE["from"]]]
    agent.supervision.add_pause({"from": "2026-12-11T10:00:00Z", "to": "2026-12-11T10:01:00Z"})
    before = len(fake.lives)
    while len(fake.lives) == before:
        clock.advance(0.5)
        agent.net_tick()
    assert [p["from"] for p in fake.lives[-1]["payload"]["agent"]["health"]["paused"]] == [
        "2026-12-11T10:00:00Z"
    ]
    clock.advance(6)
    agent.net_tick()
    assert fake.lives[-1]["payload"]["agent"]["health"]["paused"] == []
    assert fake.lives[-1]["payload"]["agent"]["health"]["last_exit"] is None


def test_at_most_ten_pauses_are_kept():
    supervision = Supervision()
    for minute in range(15):
        supervision.add_pause(
            {"from": f"2026-12-11T10:{minute:02d}:00Z", "to": f"2026-12-11T10:{minute:02d}:40Z"}
        )
    supervision.add_pause({"from": "x"})  # not a pause
    paused = supervision.paused()
    assert len(paused) == 10 and paused[0]["from"] == "2026-12-11T10:05:00Z"
