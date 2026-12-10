"""`manage.py koz_laptop`: Ko‘z on one laptop (scripts/koz-laptop.sh)."""

import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from apps.accounts.models import User
from apps.companies.models import Company
from apps.vision import conf, services
from apps.vision.management.commands.koz_laptop import role_from_name
from apps.vision.models import Agent, Camera

from .helpers import DEVICE

pytestmark = pytest.mark.django_db


def run(*args) -> dict:
    out = StringIO()
    with override_settings(DEBUG=True):
        call_command("koz_laptop", *args, "--json", stdout=out)
    return json.loads(out.getvalue())


@pytest.fixture
def laptop_owner(db):
    return User.objects.create(username="laptop-owner", telegram_id=7_000_001, first_name="Rahbar")


def test_setup_makes_the_company_its_branch_and_box_once(laptop_owner):
    first = run("setup", "--company", "911 Dorixona", "--owner-tg", str(laptop_owner.telegram_id))
    company = Company.objects.get(pk=first["company"])
    assert first["company_created"] and conf.is_on(company)
    assert company.branches.get().name == "Asosiy"
    assert company.memberships.get(user=laptop_owner).role.is_owner
    assert first["box_name"] == "Asosiy qutisi" and not first["paired"] and first["code"] is None

    again = run("setup", "--company", "911 dorixona", "--owner-tg", str(laptop_owner.telegram_id))
    assert (again["company"], again["box"]) == (first["company"], first["box"])
    assert not again["company_created"]
    assert Agent.objects.filter(company=company).count() == 1


def test_a_fresh_code_pairs_the_box(laptop_owner, client):
    result = run("setup", "--company", "911 Dorixona", "--owner-tg", "7000001", "--pair")
    assert result["code"].startswith("KOZ-")
    response = client.post(
        f"{DEVICE}pair/",
        {"code": result["code"], "host": {"hostname": "laptop", "os": "Linux", "version": "0.2.0"}},
        content_type="application/json",
    )
    assert response.status_code == 200
    assert Agent.objects.get(pk=result["box"]).paired


def test_cameras_are_switched_on_given_roles_and_suggested_zones(laptop_owner, tmp_path):
    result = run("setup", "--company", "911 Dorixona", "--owner-tg", "7000001")
    agent = Agent.objects.get(pk=result["box"])
    services.inventory(
        agent,
        [
            {"key": "nvr:1", "name": "Kassa 1", "source": "nvr", "channel": 1, "online": True},
            {"key": "nvr:2", "name": "Kirish", "source": "nvr", "channel": 2, "online": True},
            {"key": "nvr:3", "name": "IPdome", "source": "nvr", "channel": 3, "online": True},
        ],
    )
    zones = [{"id": "q1", "kind": "queue", "points": [[0.1, 0.5], [0.6, 0.5], [0.6, 0.9]]}]
    suggestion = tmp_path / "zones.json"
    suggestion.write_text(json.dumps({"nvr:3": {"role": "floor", "zones": zones}}), "utf-8")

    listed = run(
        "cameras",
        "--company",
        "911 Dorixona",
        "--enable-all",
        "--roles",
        "--apply",
        str(suggestion),
    )

    roles = {row["key"]: (row["role"], row["enabled"], row["zones"]) for row in listed["cameras"]}
    assert roles == {
        "nvr:1": ("counter", True, 0),
        "nvr:2": ("entrance", True, 0),
        "nvr:3": ("floor", True, 1),
    }
    # The owner's later choices are kept: a role or zones already set are not overwritten.
    services.update_camera(Camera.objects.get(key="nvr:3"), by=None, changes={"role": "other"})
    run("cameras", "--company", "911 Dorixona", "--roles")
    assert Camera.objects.get(key="nvr:3").role == "other"


def test_it_refuses_to_run_without_debug(laptop_owner):
    with pytest.raises(CommandError, match="DEBUG"):
        call_command("koz_laptop", "setup", "--company", "X", "--owner-tg", "7000001")


@pytest.mark.parametrize(
    ("name", "role"),
    [
        ("Kassa 2", "counter"),
        ("Касса", "counter"),
        ("Kirish eshigi", "entrance"),
        ("Savdo zali", "floor"),
        ("Ombor", "storeroom"),
        ("Camera 07", None),
    ],
)
def test_roles_read_from_camera_names(name, role):
    assert role_from_name(name) == role


def test_a_restarting_box_closes_the_alerts_of_its_last_run(laptop_owner):
    from apps.vision.models import Alert
    from apps.vision.tests.factories import make_alert

    result = run("setup", "--company", "911 Dorixona", "--owner-tg", "7000001")
    agent = Agent.objects.get(pk=result["box"])
    services.inventory(agent, [{"key": "nvr:1", "name": "Kassa", "source": "nvr", "online": True}])
    camera = Camera.objects.get(agent=agent, key="nvr:1")
    alert = make_alert(camera)
    assert alert.state == Alert.State.OPEN

    again = run("setup", "--company", "911 Dorixona", "--owner-tg", "7000001", "--close-open")

    assert again["alerts_closed"] == 1
    alert.refresh_from_db()
    assert (alert.state, alert.ending) == (Alert.State.RESOLVED, Alert.Ending.STALE)
