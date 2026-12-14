"""Live video through Daybook (docs/KOZ.md §13): a viewer's `video/` asks the box (through its
next `live/`) to publish the camera to the relay; the relay lets through only what Daybook signed;
the boxes over the video come as `meta` without a picture."""

import json
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.audit.models import AuditLog
from apps.vision import live, services, video
from apps.vision.audit_actions import VisionAction
from apps.vision.models import Agent
from apps.vision.tests.helpers import DEVICE, owner_url

pytestmark = pytest.mark.django_db

SECRET = "relay-secret-for-the-tests"
PASSPHRASE = "pharmacy0123456789"


@pytest.fixture(autouse=True)
def fresh_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def relay(settings):
    settings.KOZ_VIDEO_SRT = "srt://relay.test:8890"
    settings.KOZ_VIDEO_WHEP = "/koz-video/"
    settings.KOZ_VIDEO_PASSPHRASE = PASSPHRASE
    settings.KOZ_VIDEO_AUTH_SECRET = SECRET


def report(device, *, can_video: bool = True) -> dict:
    body = {
        "agent": {"version": "0.3.0", "fps": 4.0, "video": can_video},
        "cameras": [{"key": key, "online": True} for key in ("nvr:1", "nvr:3", "nvr:5")],
    }
    response = device.post(f"{DEVICE}live/", body, format="json")
    assert response.status_code == 200
    return response.json()


def ask(client: APIClient, body: dict, secret: str = SECRET) -> int:
    return client.post(f"{DEVICE}video-auth/?secret={secret}", body, format="json").status_code


def streamid(url: str) -> list[str]:
    return parse_qs(urlsplit(url).query)["streamid"][0].split(":")


def test_watching_as_video_asks_the_box_for_it(relay, device, owner_api, people, cameras):
    counter = cameras.counter
    url = owner_url(counter.company, f"cameras/{counter.pk}/video/")
    assert report(device)["video"] == []  # nobody watches yet

    answer = owner_api(people.manager).get(url).json()
    assert answer == {
        "video": {
            "whep": f"/koz-video/koz/{counter.pk}/whep",
            "token": answer["video"]["token"],
            "q": "hd",
            "boxes_drawn": False,  # a 0.3 box draws nothing into its video
        },
        "denied": None,
        "at": None,
        "w": None,
        "h": None,
        "people": [],
    }
    reply = report(device)
    assert reply["watch"] == []  # the pictures stay off
    [asked] = reply["video"]
    assert "q" not in asked  # a 0.3 box gets hd only, as before
    parts = urlsplit(asked["url"])
    query = parse_qs(parts.query)
    kind, path, user, token = streamid(asked["url"])
    assert asked["key"] == "nvr:3" and (parts.scheme, parts.netloc) == ("srt", "relay.test:8890")
    assert (kind, path, user) == ("publish", f"koz/{counter.pk}", "box")
    assert query["passphrase"] == [PASSPHRASE] and query["pbkeylen"] == ["32"]
    assert query["latency"] == ["400000"]

    relay_client = APIClient()
    publish = {"action": "publish", "protocol": "srt", "path": path, "user": "box"}
    assert ask(relay_client, {**publish, "password": token}) == 200
    read = {"action": "read", "protocol": "webrtc", "path": path, "token": answer["video"]["token"]}
    assert ask(relay_client, read) == 200


def test_no_video_without_the_relay_or_from_an_older_box(
    settings, relay, device, owner_api, people, cameras
):
    url = owner_url(cameras.counter.company, f"cameras/{cameras.counter.pk}/video/")
    report(device, can_video=False)  # a box from before §13
    assert owner_api(people.manager).get(url).json()["video"] is None
    assert report(device, can_video=False)["video"] == []

    settings.KOZ_VIDEO_SRT = ""  # no relay on this server
    report(device)
    assert owner_api(people.manager).get(url).json()["video"] is None
    assert report(device)["video"] == []

    settings.KOZ_VIDEO_SRT = "srt://relay.test:8890"
    report(device)
    Agent.objects.filter(pk=cameras.counter.agent_id).update(demo=True)
    assert owner_api(people.manager).get(url).json()["video"] is None


def test_the_boxes_of_a_video_come_without_a_picture(relay, device, owner_api, people, cameras):
    company = cameras.counter.company
    url = owner_url(company, f"cameras/{cameras.counter.pk}/video/")
    report(device)
    owner_api(people.manager).get(url)
    meta = {
        "at": "2026-10-21T13:31:05.400Z",
        "w": 640,
        "h": 360,
        "people": [
            {
                "track": 7,
                "box": [0.1, 0.2, 0.1, 0.4],
                "role": "customer",
                "zone": "q1",
                "wait_s": 45,
            }
        ],
    }
    for key in ("nvr:3", "nvr:5"):  # nobody watches the sales floor: its boxes are dropped
        body = {"meta": json.dumps(meta)}
        response = device.post(f"{DEVICE}frames/{key}/", body, format="multipart")
        assert response.status_code == 204

    answer = owner_api(people.manager).get(url).json()
    assert (answer["at"], answer["w"], answer["h"]) == ("2026-10-21T13:31:05.400Z", 640, 360)
    assert answer["people"] == [
        {"track": 7, "box": [0.1, 0.2, 0.1, 0.4], "role": "customer", "zone": "q1", "wait_s": 45}
    ]
    assert live.meta(cameras.floor.pk) is None
    frame = owner_url(company, f"cameras/{cameras.counter.pk}/frame/")
    assert owner_api(people.manager).get(frame).status_code == 204  # no picture came


def test_only_members_who_may_watch_get_the_video_and_a_first_look_is_audited(
    relay, device, owner_api, people, cameras
):
    url = owner_url(cameras.counter.company, f"cameras/{cameras.counter.pk}/video/")
    report(device)
    assert owner_api(people.reader).get(url).status_code == 403
    assert live.video_watched([cameras.counter.pk]) == set()
    for _look in range(3):
        assert owner_api(people.manager).get(url).status_code == 200
    entries = AuditLog.objects.filter(action=VisionAction.LIVE_VIEWED)
    assert entries.count() == 1 and entries.get().details.get("video") is True
    assert live.video_watched([cameras.counter.pk]) == {cameras.counter.pk}


def test_the_relay_lets_through_only_what_daybook_signed(relay, monkeypatch, box, people, cameras):
    counter = cameras.counter
    _kind, path, _user, token = streamid(video.publish_url(counter))
    reader = video.read_info(counter, people.manager.pk)["token"]
    client = APIClient()
    publish = {"action": "publish", "protocol": "srt", "path": path, "user": "box"}
    publish["password"] = token
    read = {"action": "read", "protocol": "webrtc", "path": path, "token": reader}

    assert ask(client, publish) == 200 and ask(client, read) == 200
    assert ask(client, publish, secret="wrong") == 401
    assert ask(client, publish, secret="") == 401
    assert ask(client, {**publish, "path": f"koz/{cameras.floor.pk}"}) == 401  # another camera
    assert ask(client, {**publish, "protocol": "rtsp"}) == 401
    assert ask(client, {**publish, "password": token[:-2]}) == 401
    assert ask(client, {**publish, "password": reader}) == 401  # a viewer's token can't publish
    assert ask(client, {**read, "token": token}) == 401  # nor a box's read
    assert ask(client, {**read, "protocol": "srt"}) == 401  # reading over SRT is never allowed
    assert ask(client, {"action": "api", "protocol": "", "path": "", "token": reader}) == 401
    assert ask(client, {**publish, "path": "koz/../1"}) == 401

    monkeypatch.setattr(video, "READ_MAX_AGE", -1)  # a minute later
    assert ask(client, read) == 401 and ask(client, publish) == 200
    monkeypatch.setattr(video, "PUBLISH_MAX_AGE", -1)  # ten minutes later
    assert ask(client, publish) == 401
    monkeypatch.undo()

    services.remove_agent(box, by=people.manager)
    assert ask(client, publish) == 401  # a removed box publishes nothing any more
