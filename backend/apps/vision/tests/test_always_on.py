"""The box keeps itself running and says why it stopped (docs/KOZ.md §14): its health in live/,
its interruptions on the boxes' list, cameras that get their role from their names, a camera size
that survives a stream the box closed, and secrets kept out of the access log."""

from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.core.logredact import redact
from apps.vision import live, services
from apps.vision.audit_actions import VisionAction
from apps.vision.models import Alert, Camera
from apps.vision.roles import role_for_name
from apps.vision.tests.helpers import DEVICE, jpeg, owner_url, upload

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def fresh_cache():
    cache.clear()
    yield
    cache.clear()


def live_report(health: dict | None) -> dict:
    agent = {"version": "0.4.0", "fps": 4.0, "video": True, "video_v": 2}
    if health is not None:
        agent["health"] = health
    return {"agent": agent, "cameras": [{"key": "nvr:3", "online": True}]}


HEALTH = {
    "up_s": 3600,
    "worker_up_s": 300,
    "restarts": 1,
    "last_exit": {"at": "2026-12-11T08:46:13Z", "why": "crash", "detail": "MemoryError"},
    "paused": [{"from": "2026-12-11T08:36:25Z", "to": "2026-12-11T08:45:52Z"}],
    "ram_mb": 812,
    "ram_free_mb": 2100,
    "ram_total_mb": 12000,
    "cpu_name": "11th Gen Intel(R) Core(TM) i5-1135G7",
    "threads": 8,
    "engine": "dml",
    "adapter": "Intel(R) Iris(R) Xe Graphics",
    "model": "yolox_s",
    "precise": "yolox_m",
    "measured": {"yolox_tiny": 41.0, "yolox_s": 13.1},
    "budget": 9.6,
    "analysed": 5,
    "decoding": 6,
    "cameras": 25,
    "os": "Windows 10 (19045)",
    "background": True,
    "awake": True,
    "password": "never kept",  # a key the contract doesn't name is dropped
}


def test_the_box_tells_its_health_and_why_it_stopped(device, box, cameras, owner_api, people):
    response = device.post(f"{DEVICE}live/", live_report(HEALTH), format="json")
    assert response.status_code == 200
    box.refresh_from_db()
    assert box.health["engine"] == "dml"
    assert box.health["measured"] == {"yolox_tiny": 41.0, "yolox_s": 13.1}
    assert "password" not in box.health and box.health["at"]
    assert [item["why"] for item in box.interruptions] == ["crash", "paused"]
    crash = box.interruptions[0]
    assert crash["from"] == "2026-12-11T08:46:13Z" and crash["detail"] == "MemoryError"

    # told again (until Daybook answered 200) it is kept once
    device.post(f"{DEVICE}live/", live_report(HEALTH), format="json")
    box.refresh_from_db()
    assert len(box.interruptions) == 2

    row = owner_api(people.manager).get(owner_url(box.company, "agents/")).json()[0]
    assert row["health"]["cpu_name"].startswith("11th Gen") and row["health"]["restarts"] == 1
    assert [item["why"] for item in row["interruptions"]] == ["crash", "paused"]


def test_daybook_s_own_offline_time_shows_when_the_box_never_explained_it(
    device, box, cameras, owner_api, people
):
    now = timezone.now()
    Alert.objects.create(
        company=box.company,
        kind=Alert.Kind.AGENT_OFFLINE,
        branch=box.branch,
        agent=box,
        started_at=now - timedelta(days=3),
        last_event_at=now - timedelta(days=3),
        resolved_at=now - timedelta(days=2),
        state=Alert.State.RESOLVED,
    )
    explained = Alert.objects.create(
        company=box.company,
        kind=Alert.Kind.AGENT_OFFLINE,
        branch=box.branch,
        agent=box,
        started_at=now - timedelta(hours=2),
        last_event_at=now - timedelta(hours=2),
        resolved_at=now - timedelta(hours=1),
        state=Alert.State.RESOLVED,
    )
    paused = {
        "worker_up_s": 10,
        "paused": [
            {
                "from": (explained.started_at - timedelta(minutes=1)).isoformat(),
                "to": (explained.resolved_at + timedelta(minutes=1)).isoformat(),
            }
        ],
    }
    device.post(f"{DEVICE}live/", live_report(paused), format="json")
    row = owner_api(people.manager).get(owner_url(box.company, "agents/")).json()[0]
    assert [item["why"] for item in row["interruptions"]] == ["paused", "offline"]
    assert row["interruptions"][1]["to"] is not None


def test_a_box_older_than_04_has_no_health(device, box, cameras, owner_api, people):
    device.post(f"{DEVICE}live/", live_report(None), format="json")
    row = owner_api(people.manager).get(owner_url(box.company, "agents/")).json()[0]
    assert row["health"] is None and row["interruptions"] == []


def test_health_is_written_at_most_once_a_minute(device, box, cameras):
    calm = {"up_s": 10, "worker_up_s": 10, "ram_mb": 500}
    device.post(f"{DEVICE}live/", live_report(calm), format="json")
    box.refresh_from_db()
    assert box.health["ram_mb"] == 500
    device.post(f"{DEVICE}live/", live_report({**calm, "ram_mb": 900}), format="json")
    box.refresh_from_db()
    assert box.health["ram_mb"] == 500  # the next minute writes it
    live.forget_seen(box.pk)
    device.post(f"{DEVICE}live/", live_report({**calm, "ram_mb": 900}), format="json")
    box.refresh_from_db()
    assert box.health["ram_mb"] == 900


def test_bad_health_is_dropped_not_refused(device, box, cameras):
    junk = {"up_s": "long", "last_exit": {"at": "yesterday", "why": "aliens"}, "paused": "often"}
    response = device.post(f"{DEVICE}live/", live_report(junk), format="json")
    assert response.status_code == 200
    box.refresh_from_db()
    assert box.health is None and box.interruptions == []


@pytest.mark.parametrize(
    ("name", "role"),
    [
        ("kassa 1", "counter"),
        ("Касса 2", "counter"),
        ("Kirish", "entrance"),
        ("Вход", "entrance"),
        ("zal 2 oldi", "floor"),
        ("parf 1", "floor"),
        ("sklad kirish", "storeroom"),
        ("Sklad parf", "storeroom"),
        ("oshxona", "other"),
        ("Camera 01", "other"),
        ("", "other"),
    ],
)
def test_a_camera_s_name_suggests_its_role(name, role):
    assert role_for_name(name) == role


def test_new_cameras_get_the_role_their_name_suggests(box):
    services.inventory(
        box,
        [
            {"key": "nvr:6", "name": "kassa 1", "source": "nvr", "channel": 6},
            {"key": "nvr:11", "name": "sklad kirish", "source": "nvr", "channel": 11},
            {"key": "nvr:24", "name": "Camera 01", "source": "nvr", "channel": 24},
        ],
    )
    roles = dict(box.cameras.values_list("key", "role"))
    assert roles == {"nvr:6": "counter", "nvr:11": "storeroom", "nvr:24": "other"}
    assert not box.cameras.filter(enabled=True).exists()


def test_suggest_roles_changes_only_cameras_still_other(box, owner_api, people):
    services.inventory(
        box,
        [
            {"key": "nvr:6", "name": "Camera 01", "source": "nvr", "channel": 6},
            {"key": "nvr:7", "name": "zal 4", "source": "nvr", "channel": 7},
            {"key": "nvr:8", "name": "kassa 2", "source": "nvr", "channel": 8},
        ],
    )
    # as on 0.10.0, where every camera started as `other`
    box.cameras.update(role=Camera.Role.OTHER)
    box.cameras.filter(key="nvr:8").update(role=Camera.Role.FLOOR)  # set by hand: kept
    url = owner_url(box.company, "cameras/suggest-roles/")
    assert owner_api(people.reader).post(url, {}, format="json").status_code == 403
    answer = owner_api(people.manager).post(url, {}, format="json")
    assert answer.status_code == 200
    changed = [(item["name"], item["role"]) for item in answer.json()["changed"]]
    assert changed == [("zal 4", "floor")]
    assert dict(box.cameras.values_list("key", "role")) == {
        "nvr:6": "other",
        "nvr:7": "floor",
        "nvr:8": "floor",
    }
    log = AuditLog.objects.get(action=VisionAction.CAMERA_CHANGED)
    assert log.details["suggested"] is True


def test_a_closed_stream_keeps_the_camera_s_size(box):
    services.inventory(box, [{"key": "nvr:2", "name": "parf 2", "w": 640, "h": 480}])
    services.inventory(box, [{"key": "nvr:2", "name": "parf 2", "w": None, "h": None}])
    assert box.cameras.get(key="nvr:2").width == 640


def test_a_snapshot_gives_a_camera_its_size_when_it_had_none(box, device):
    services.inventory(box, [{"key": "nvr:9", "name": "zal 1"}])
    response = device.post(
        f"{DEVICE}cameras/nvr:9/snapshot/", {"image": upload(jpeg(704, 576))}, format="multipart"
    )
    assert response.status_code == 204
    camera = box.cameras.get(key="nvr:9")
    assert (camera.width, camera.height) == (704, 576)


def test_the_relay_secret_stays_out_of_the_access_log():
    line = "POST /api/v1/devices/koz/video-auth/?secret=6710abcdef0123456789 HTTP/1.1"
    assert redact(line) == "POST /api/v1/devices/koz/video-auth/?secret=6710… HTTP/1.1"
    assert redact("GET /x/?a=1&token=SECRETSECRET&b=2") == "GET /x/?a=1&token=SECR…&b=2"
