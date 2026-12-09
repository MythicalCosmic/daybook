"""`GET live/`: the shape of the contract, who sees which section, branch scope, tenancy and
the day's validation."""

from datetime import timedelta

import pytest

from apps.attendance.models import AttendanceRecord
from apps.companies.models import Branch
from apps.companies.tests.factories import CompanyFactory
from apps.live.tests.conftest import DAY, NOW, Day, local
from apps.members.tests.factories import MembershipFactory
from apps.tasks.models import Task

pytestmark = pytest.mark.django_db

TOP = {
    "date",
    "is_today",
    "now",
    "timezone",
    "window",
    "company",
    "branches",
    "people",
    "attendance",
    "tasks",
    "readings",
    "sales",
}


@pytest.fixture
def busy(make, staff, chilonzor, yunusobod):
    """Ali on time at Chilonzor (still in), Vali late and gone, Sara absent; three tasks,
    two fridge readings (one out of range), two receipts."""
    make.shift(staff.ali, chilonzor, local(DAY, 8), local(DAY, 20))
    make.shift(staff.vali, chilonzor, local(DAY, 8), local(DAY, 14))
    make.shift(staff.sara, yunusobod, local(DAY, 9), local(DAY, 21))
    make.stay(staff.ali, chilonzor, local(DAY, 7, 52))
    make.stay(
        staff.vali,
        chilonzor,
        local(DAY, 8, 17),
        local(DAY, 10, 5),
        late_minutes=17,
        is_late=True,
        in_source=AttendanceRecord.Source.APP,
    )
    make.away(staff.sara, yunusobod, DAY)
    shelves = make.task(
        staff.ali,
        chilonzor,
        local(DAY, 10),
        by=staff.manager,
        done=local(DAY, 9, 41),
        title="Polkalar hisoboti",
        proof_text="Hammasi joyida",
    )
    make.task(staff.vali, chilonzor, local(DAY, 9), by=staff.manager, title="Kassa")
    make.task(staff.sara, yunusobod, local(DAY, 18), by=staff.manager, title="Buyurtma")
    fridge = make.task(
        staff.ali,
        chilonzor,
        local(DAY, 9),
        by=staff.manager,
        done=local(DAY, 9, 5),
        title="Muzlatgich",
        proof="readings",
    )
    make.reading(fridge, chilonzor, local(DAY, 9, 5), "5.1", by=staff.ali)
    make.reading(fridge, chilonzor, local(DAY, 9, 6), "9.4", by=staff.ali)
    make.sale(chilonzor, local(DAY, 9, 3), "125000.00")
    make.sale(chilonzor, local(DAY, 9, 14), "40000.50")
    return shelves


def test_the_owner_gets_the_whole_day_in_the_contracts_shape(get_live, staff, busy, freeze):
    response = get_live(staff.owner)

    assert response.status_code == 200
    data = response.json()
    assert set(data) == TOP
    assert data["date"] == "2026-10-21"
    assert data["is_today"] is True
    assert data["now"] == "2026-10-21T10:30:00+05:00"
    assert data["timezone"] == "Asia/Tashkent"
    assert data["company"] == {"id": staff.owner.company_id, "name": "Shifo"}
    chilonzor = data["branches"][0]
    assert chilonzor | {"id": 0} == {
        "id": 0,
        "name": "Chilonzor",
        "code": "CHL",
        "kind": "pharmacy",
        "opens_at": "08:00",
        "closes_at": "21:00",
        "open_24h": False,
        "open_today": True,
        "address": "Bunyodkor 1",
        "lat": 41.28568,
        "lng": 69.20343,
    }
    assert [branch["name"] for branch in data["branches"]] == ["Chilonzor", "Yunusobod"]
    assert data["branches"][1]["lat"] is None

    people = {person["id"]: person for person in data["people"]}
    assert set(people) == {staff.ali.pk, staff.vali.pk, staff.sara.pk}
    assert people[staff.ali.pk] == {
        "id": staff.ali.pk,
        "name": "Ali Valiyev",
        "short": "Ali V.",
        "initials": "AV",
        "position": "Farmatsevt",
        "pharmacist": False,
        "avatar": None,
    }

    attendance = data["attendance"]
    assert [row["person"] for row in attendance["expected"]] == [
        staff.ali.pk,
        staff.vali.pk,
        staff.sara.pk,
    ]
    assert attendance["expected"][0] | {"person": 0, "branch": 0} == {
        "person": 0,
        "branch": 0,
        "start": "2026-10-21T08:00:00+05:00",
        "end": "2026-10-21T20:00:00+05:00",
    }
    ali, vali = attendance["stays"]
    assert ali | {"id": 0, "person": 0, "branch": 0} == {
        "id": 0,
        "person": 0,
        "branch": 0,
        "in": "2026-10-21T07:52:00+05:00",
        "out": None,
        "source": "face",
        "late_min": 0,
        "status": "open",
    }
    assert (vali["person"], vali["late_min"], vali["status"], vali["source"]) == (
        staff.vali.pk,
        17,
        "closed",
        "app",
    )
    assert vali["out"] == "2026-10-21T10:05:00+05:00"
    assert attendance["absent"] == [
        {"person": staff.sara.pk, "branch": data["branches"][1]["id"], "status": "absent"}
    ]

    tasks = {task["title"]: task for task in data["tasks"]["items"]}
    assert [task["due"] for task in data["tasks"]["items"]] == sorted(
        task["due"] for task in data["tasks"]["items"]
    )
    assert tasks["Polkalar hisoboti"] | {"id": 0, "branch": 0} == {
        "id": 0,
        "title": "Polkalar hisoboti",
        "branch": 0,
        "person": staff.ali.pk,
        "due": "2026-10-21T10:00:00+05:00",
        "done": "2026-10-21T09:41:00+05:00",
        "status": "done",
        "late": False,
        "proof": "text",
    }
    assert (tasks["Kassa"]["late"], tasks["Kassa"]["done"], tasks["Kassa"]["proof"]) == (
        True,
        None,
        None,
    )
    assert tasks["Buyurtma"]["late"] is False  # due 18:00, it is 10:30
    assert tasks["Muzlatgich"]["proof"] == "reading"

    readings = data["readings"]
    assert len(readings["points"]) == 1
    point = readings["points"][0]
    assert point | {"id": 0, "branch": 0} == {
        "id": 0,
        "name": "Muzlatgich 1",
        "branch": 0,
        "unit": "°C",
        "min": 2.0,
        "max": 8.0,
    }
    assert readings["items"] == [
        {
            "point": point["id"],
            "at": "2026-10-21T09:05:00+05:00",
            "value": 5.1,
            "ok": True,
            "person": staff.ali.pk,
        },
        {
            "point": point["id"],
            "at": "2026-10-21T09:06:00+05:00",
            "value": 9.4,
            "ok": False,
            "person": staff.ali.pk,
        },
    ]

    assert data["sales"] == {
        "currency": "UZS",
        "buckets": [
            {
                "branch": data["branches"][0]["id"],
                "at": "2026-10-21T09:00:00+05:00",
                "amount": "165000.50",
                "count": 2,
            }
        ],
    }
    # Chilonzor opens at 08:00, Ali came at 07:52: from 07:00; Yunusobod closes at 22:00.
    assert data["window"] == {
        "start": "2026-10-21T07:00:00+05:00",
        "end": "2026-10-21T23:00:00+05:00",
    }


def test_sections_follow_the_viewers_permissions(get_live, staff, busy, freeze):
    # The accountant: attendance and sales, but not everyone's tasks.
    data = get_live(staff.accountant).json()
    assert data["attendance"] is not None
    assert data["sales"] is not None
    assert data["tasks"] is None
    assert data["readings"] is None


def test_sections_are_null_while_their_module_is_off(get_live, shop, staff, busy, freeze):
    shop.features = []
    shop.save(update_fields=["features"])

    data = get_live(staff.owner).json()

    assert data["attendance"] is None
    assert data["sales"] is None
    assert data["tasks"] is not None  # tasks have no switch
    # Nobody the attendance section would name is listed for it.
    assert {person["id"] for person in data["people"]} == {
        staff.ali.pk,
        staff.vali.pk,
        staff.sara.pk,
    }


def test_without_attendance_view_the_endpoint_is_forbidden(get_live, shop, member, freeze):
    pharmacist = member.registered(shop, "Pharmacist")
    assert get_live(pharmacist).status_code == 403


def test_a_branch_lead_sees_only_their_branch(get_live, staff, busy, chilonzor, freeze):
    data = get_live(staff.lead).json()

    assert [branch["name"] for branch in data["branches"]] == ["Chilonzor"]
    assert {row["branch"] for row in data["attendance"]["expected"]} == {chilonzor.pk}
    assert data["attendance"]["absent"] == []
    assert {task["branch"] for task in data["tasks"]["items"]} == {chilonzor.pk}
    assert staff.sara.pk not in {person["id"] for person in data["people"]}
    assert data["sales"] is None  # no sales.view


def test_one_branch_narrows_everything(get_live, staff, busy, yunusobod, freeze):
    data = get_live(staff.owner, branch=yunusobod.pk).json()

    assert [branch["id"] for branch in data["branches"]] == [yunusobod.pk]
    assert [row["person"] for row in data["attendance"]["expected"]] == [staff.sara.pk]
    assert data["attendance"]["stays"] == []
    assert [task["title"] for task in data["tasks"]["items"]] == ["Buyurtma"]
    assert data["readings"] is None  # nothing measured at Yunusobod
    assert data["sales"]["buckets"] == []


def test_a_branch_outside_the_scope_or_company_is_not_found(
    get_live, staff, busy, yunusobod, other_company, freeze
):
    assert get_live(staff.lead, branch=yunusobod.pk).status_code == 404
    elsewhere = other_company.branches.get()
    assert get_live(staff.owner, branch=elsewhere.pk).status_code == 404
    yunusobod.is_active = False
    yunusobod.save(update_fields=["is_active"])
    assert get_live(staff.owner, branch=yunusobod.pk).status_code == 404
    assert get_live(staff.owner, branch="abc").status_code == 400


def test_another_companys_rows_never_come(get_live, staff, busy, other_company, member, freeze):
    other_company.features = ["attendance", "sales"]
    other_company.save(update_fields=["features"])
    branch = other_company.branches.get()
    stranger = member.registered(other_company, "Employee", home_branch=branch)
    theirs = Day(other_company)
    theirs.shift(stranger, branch, local(DAY, 8), local(DAY, 17))
    theirs.stay(stranger, branch, local(DAY, 8))
    theirs.task(stranger, branch, local(DAY, 12), by=stranger, kind=Task.Kind.ASSIGNED)
    theirs.sale(branch, local(DAY, 9), "1000.00")

    data = get_live(staff.owner).json()

    assert stranger.pk not in {person["id"] for person in data["people"]}
    assert branch.pk not in {row["id"] for row in data["branches"]}
    assert branch.pk not in {row["branch"] for row in data["attendance"]["stays"]}
    assert branch.pk not in {row["branch"] for row in data["sales"]["buckets"]}
    assert all(task["person"] != stranger.pk for task in data["tasks"]["items"])
    # And their owner can't read ours by putting our id in the URL.
    owner = member.registered(other_company, "Owner")
    assert get_live(owner).status_code == 404


def test_the_day_is_validated(get_live, staff, freeze):
    assert get_live(staff.owner, date="2026-10-22").status_code == 400  # tomorrow
    assert get_live(staff.owner, date="21.10.2026").status_code == 400
    too_old = DAY - timedelta(days=401)
    assert get_live(staff.owner, date=too_old.isoformat()).status_code == 400
    oldest = DAY - timedelta(days=400)
    response = get_live(staff.owner, date=oldest.isoformat())
    assert response.status_code == 200
    assert response.json()["is_today"] is False


def test_a_past_day_is_not_today_and_keeps_its_rows(get_live, staff, make, chilonzor, freeze):
    yesterday = DAY - timedelta(days=1)
    make.shift(staff.ali, chilonzor, local(yesterday, 8), local(yesterday, 20))
    make.stay(staff.ali, chilonzor, local(yesterday, 7, 58), local(yesterday, 20, 3))

    data = get_live(staff.owner, date=yesterday.isoformat()).json()

    assert data["is_today"] is False
    assert data["date"] == yesterday.isoformat()
    assert data["attendance"]["stays"][0]["out"] == "2026-10-20T20:03:00+05:00"
    # Today shows nothing of yesterday's closed day.
    assert get_live(staff.owner).json()["attendance"]["stays"] == []


def test_a_company_without_branches_hours_or_rows_still_answers(get_live, shop, member, freeze):
    Branch.objects.filter(company=shop).update(opens_at=None, closes_at=None)
    owner = member.registered(shop, "Owner")
    data = get_live(owner, date=(NOW.date() - timedelta(days=3)).isoformat()).json()
    assert data["attendance"] == {"expected": [], "stays": [], "absent": []}
    assert data["tasks"] == {"items": []}
    assert data["readings"] is None
    assert data["sales"] == {"currency": "UZS", "buckets": []}
    assert data["people"] == []
    assert data["window"] == {
        "start": "2026-10-18T07:00:00+05:00",
        "end": "2026-10-18T21:00:00+05:00",
    }


def test_membership_of_another_company_cannot_use_the_endpoint(get_live, shop, freeze):
    other = CompanyFactory()
    outsider = MembershipFactory(company=other)
    assert get_live(outsider).status_code == 404
