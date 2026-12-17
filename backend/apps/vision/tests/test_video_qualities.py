"""Live video 0.4 (docs/KOZ.md §13): two qualities per camera, a box that draws the boxes in, the
upload budget, the wall's batch, and the live page that makes its boxes report every second."""

from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.vision import live
from apps.vision.models import VisionSettings
from apps.vision.tests.helpers import DEVICE, owner_url

pytestmark = pytest.mark.django_db

SECRET = "relay-secret-for-the-tests"
PASSPHRASE = "pharmacy0123456789"
KEYS = ("nvr:1", "nvr:3", "nvr:5")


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


def report(device, *, v2: bool = True, states: dict | None = None) -> dict:
    agent = {"version": "0.4.0", "fps": 4.0, "video": True}
    if v2:
        agent["video_v"] = 2
    body = {
        "agent": agent,
        "cameras": [
            {
                "key": key,
                "online": True,
                **({"video": states[key]} if key in (states or {}) else {}),
            }
            for key in KEYS
        ],
    }
    response = device.post(f"{DEVICE}live/", body, format="json")
    assert response.status_code == 200, response.content
    return response.json()


def path_and_token(url: str) -> tuple[str, str]:
    _kind, path, _user, token = parse_qs(urlsplit(url).query)["streamid"][0].split(":")
    return path, token


def relay_says(body: dict) -> int:
    client = APIClient()
    return client.post(f"{DEVICE}video-auth/?secret={SECRET}", body, format="json").status_code


def test_a_04_box_gets_both_qualities_with_their_own_paths(
    relay, device, owner_api, people, cameras
):
    company = cameras.counter.company
    report(device)
    manager = owner_api(people.manager)
    hd = manager.get(owner_url(company, f"cameras/{cameras.counter.pk}/video/?q=hd")).json()
    sd = manager.get(owner_url(company, f"cameras/{cameras.floor.pk}/video/?q=sd")).json()
    assert hd["video"]["whep"] == f"/koz-video/koz/{cameras.counter.pk}/whep"
    assert sd["video"]["whep"] == f"/koz-video/koz/{cameras.floor.pk}/sd/whep"
    assert hd["video"]["boxes_drawn"] is True and sd["video"]["q"] == "sd"
    assert hd["denied"] is None

    reply = report(device)
    entries = {(entry["key"], entry["q"]): entry["url"] for entry in reply["video"]}
    assert set(entries) == {("nvr:3", "hd"), ("nvr:5", "sd")}
    sd_path, sd_token = path_and_token(entries[("nvr:5", "sd")])
    hd_path, _hd_token = path_and_token(entries[("nvr:3", "hd")])
    assert (sd_path, hd_path) == (f"koz/{cameras.floor.pk}/sd", f"koz/{cameras.counter.pk}")

    publish = {"action": "publish", "protocol": "srt", "user": "box"}
    assert relay_says({**publish, "path": sd_path, "password": sd_token}) == 200
    # a token is for one quality: the sd token can't publish the floor's hd
    assert relay_says({**publish, "path": f"koz/{cameras.floor.pk}", "password": sd_token}) == 401
    read = {"action": "read", "protocol": "webrtc", "token": sd["video"]["token"]}
    assert relay_says({**read, "path": sd_path}) == 200
    assert relay_says({**read, "path": f"koz/{cameras.floor.pk}"}) == 401
    assert relay_says({**read, "path": "koz/1/hd"}) == 401


def test_an_old_box_gets_hd_only_and_draws_nothing_in(relay, device, owner_api, people, cameras):
    company = cameras.counter.company
    report(device, v2=False)
    manager = owner_api(people.manager)
    sd = manager.get(owner_url(company, f"cameras/{cameras.floor.pk}/video/?q=sd")).json()
    assert sd["video"] is None and sd["denied"] == "no_video"
    hd = manager.get(owner_url(company, f"cameras/{cameras.counter.pk}/video/")).json()
    assert hd["video"]["boxes_drawn"] is False
    assert [sorted(entry) for entry in report(device, v2=False)["video"]] == [["key", "url"]]


def test_the_budget_grants_hd_first_then_the_latest_sd(relay, device, owner_api, people, cameras):
    company = cameras.counter.company
    VisionSettings.objects.filter(company=company).update(video_kbps=1600)
    report(device)
    manager = owner_api(people.manager)
    # 1600: one hd (1000) and two sd (300 each); the third sd doesn't fit
    for camera in (cameras.door, cameras.floor, cameras.counter):
        manager.get(owner_url(company, f"cameras/{camera.pk}/video/?q=sd"))
    answer = manager.get(owner_url(company, f"cameras/{cameras.counter.pk}/video/?q=hd")).json()
    assert answer["video"] is not None
    reply = report(device)
    granted = {(entry["key"], entry["q"]) for entry in reply["video"]}
    # 1600 - 1000 = 600 for sd: the two latest asks (the floor, then the counter), not the door
    assert granted == {("nvr:3", "hd"), ("nvr:5", "sd"), ("nvr:3", "sd")}

    VisionSettings.objects.filter(company=company).update(video_kbps=500)
    reply = report(device)  # below one hd: the latest hd still plays, no sd at all
    assert {(entry["key"], entry["q"]) for entry in reply["video"]} == {("nvr:3", "hd")}


def test_a_slow_box_keeps_its_sd_but_gets_no_new_one(relay, device, owner_api, people, cameras):
    company = cameras.counter.company
    report(device)
    manager = owner_api(people.manager)
    manager.get(owner_url(company, f"cameras/{cameras.floor.pk}/video/?q=sd"))
    assert {(e["key"], e["q"]) for e in report(device)["video"]} == {("nvr:5", "sd")}
    reply = report(device, states={"nvr:5": {"sd": "slow"}})
    assert live.slow(cameras.floor.agent_id)
    manager.get(owner_url(company, f"cameras/{cameras.floor.pk}/video/?q=sd"))
    late = manager.get(owner_url(company, f"cameras/{cameras.door.pk}/video/?q=sd")).json()
    assert late["video"] is None and late["denied"] == "budget"
    reply = report(device)
    assert {(e["key"], e["q"]) for e in reply["video"]} == {("nvr:5", "sd")}
    assert live.reports([cameras.floor.pk])[cameras.floor.pk]["video"] == {}


def test_the_wall_asks_for_its_tiles_in_one_call(relay, device, owner_api, people, cameras):
    company = cameras.counter.company
    report(device)
    manager = owner_api(people.manager)
    url = owner_url(company, "videos/")
    body = {"sd": [cameras.door.pk, cameras.floor.pk, 999999], "hd": [cameras.counter.pk]}
    answer = manager.post(url, body, format="json")
    assert answer.status_code == 200
    data = answer.json()
    ids = {str(camera.pk) for camera in (cameras.door, cameras.floor, cameras.counter)}
    assert set(data["videos"]) == ids
    hd_link = data["videos"][str(cameras.counter.pk)]["hd"]["whep"]
    assert hd_link.endswith(f"koz/{cameras.counter.pk}/whep")
    assert data["videos"][str(cameras.door.pk)]["sd"]["boxes_drawn"] is True
    assert data["denied"] == {}
    granted = {(entry["key"], entry["q"]) for entry in report(device)["video"]}
    assert granted == {("nvr:1", "sd"), ("nvr:5", "sd"), ("nvr:3", "hd")}

    too_many = manager.post(url, {"sd": list(range(1, 32))}, format="json")
    assert too_many.status_code == 400
    reader = owner_api(people.reader)  # may see Ko‘z, may not watch it
    assert reader.post(url, body, format="json").status_code == 403


def test_one_wall_call_is_granted_in_its_own_order(relay, device, owner_api, people, cameras):
    company = cameras.counter.company
    VisionSettings.objects.filter(company=company).update(video_kbps=600)  # two sd
    report(device)
    manager = owner_api(people.manager)
    # largest tile first: the counter, the door, then the floor
    body = {"sd": [cameras.counter.pk, cameras.door.pk, cameras.floor.pk]}
    data = manager.post(owner_url(company, "videos/"), body, format="json").json()
    assert set(data["videos"]) == {str(cameras.counter.pk), str(cameras.door.pk)}
    assert data["denied"] == {str(cameras.floor.pk): "budget"}
    granted = {(entry["key"], entry["q"]) for entry in report(device)["video"]}
    assert granted == {("nvr:3", "sd"), ("nvr:1", "sd")}


def test_the_wall_hears_why_a_tile_stays_pictures(relay, device, owner_api, people, cameras, box):
    company = cameras.counter.company
    manager = owner_api(people.manager)
    url = owner_url(company, "videos/")
    answer = manager.post(url, {"sd": [cameras.floor.pk]}, format="json").json()
    assert answer == {"videos": {}, "denied": {str(cameras.floor.pk): "offline"}}
    report(device, v2=False)
    answer = manager.post(url, {"sd": [cameras.floor.pk]}, format="json").json()
    assert answer["denied"] == {str(cameras.floor.pk): "no_video"}


def test_the_live_page_makes_its_boxes_report_every_second(
    relay, device, owner_api, people, cameras
):
    company = cameras.counter.company
    assert report(device)["fast"] is False
    assert owner_api(people.manager).get(owner_url(company, "live/")).status_code == 200
    assert report(device)["fast"] is True
    cache.clear()
    head = owner_api(people.head)  # sees only Chilonzor: marks that branch
    head.get(owner_url(company, "live/"))
    assert report(device)["fast"] is True


def test_asks_expire_and_old_asks_count_as_the_oldest(relay, cameras):
    live.watch_video(cameras.counter.pk, "sd")
    cache.set(f"vision:video:{cameras.floor.pk}", 1, 6)  # how 0.10.0 marked an hd ask
    asks = live.video_asks([cameras.counter.pk, cameras.floor.pk])
    assert asks[(cameras.floor.pk, "hd")] == 0.0 and asks[(cameras.counter.pk, "sd")] > 0
    assert live.video_watched([cameras.counter.pk, cameras.floor.pk]) == {
        cameras.counter.pk,
        cameras.floor.pk,
    }
    assert timedelta(seconds=live.VIDEO_TTL) == timedelta(seconds=6)
