"""`apps.live.services`: the window, the day's edges in the company's time zone, overnight
shifts, tasks' done and late, readings points, sales quarters, the cache and the number of
queries."""

from datetime import time, timedelta

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.attendance.models import AttendanceRecord
from apps.companies.models import Branch
from apps.hr import conf as hr_conf
from apps.live import services
from apps.live.tests.conftest import DAY, NOW, local
from apps.sales import conf as sales_conf
from apps.sales.models import Sale, SalesSettings
from apps.tasks.models import Proof, Task, TaskTemplate

pytestmark = pytest.mark.django_db


def build(company, member, day=DAY, **kwargs):
    return services.build_day(company, day, membership=member, now=NOW, **kwargs)


# The window ---------------------------------------------------------------------------------


def test_the_window_runs_from_the_first_opening_to_the_last_closing(shop, staff):
    past = DAY - timedelta(days=2)
    window = build(shop, staff.owner, past)["window"]
    # Chilonzor 08:00 to 21:00, Yunusobod 09:00 to 22:00: half an hour either side, to the hour.
    assert window == {"start": "2026-10-19T07:00:00+05:00", "end": "2026-10-19T23:00:00+05:00"}


def test_events_outside_the_hours_widen_the_window(shop, staff, make, chilonzor):
    past = DAY - timedelta(days=2)
    make.stay(staff.ali, chilonzor, local(past, 6, 10), local(past, 22, 40))
    window = build(shop, staff.owner, past)["window"]
    # 06:10 less half an hour is 05:40, down to 05:00; 22:40 plus half an hour runs past
    # midnight, so the day is drawn to its end.
    assert window == {"start": "2026-10-19T05:00:00+05:00", "end": "2026-10-20T00:00:00+05:00"}


def test_a_branch_open_around_the_clock_shows_the_whole_day(shop, staff, yunusobod):
    yunusobod.open_24h = True
    yunusobod.save(update_fields=["open_24h"])
    window = build(shop, staff.owner)["window"]
    assert window == {"start": "2026-10-21T00:00:00+05:00", "end": "2026-10-22T00:00:00+05:00"}
    # One branch only: Chilonzor's own hours.
    chilonzor = shop.branches.get(name="Chilonzor")
    past = DAY - timedelta(days=1)
    window = build(shop, staff.owner, past, branch=chilonzor)["window"]
    assert window == {"start": "2026-10-20T07:00:00+05:00", "end": "2026-10-20T22:00:00+05:00"}


def test_today_the_current_moment_is_inside_the_window(shop, staff):
    Branch.objects.filter(company=shop).update(opens_at=time(12), closes_at=time(14))
    window = services.build_day(shop, DAY, membership=staff.owner, now=local(DAY, 22, 10))["window"]
    assert window == {"start": "2026-10-21T11:00:00+05:00", "end": "2026-10-21T23:00:00+05:00"}


def test_closed_days_and_late_closings(shop, staff, chilonzor, yunusobod):
    # Yunusobod is closed on Wednesdays; Chilonzor closes after midnight.
    yunusobod.open_weekdays = [0, 1, 3, 4, 5, 6]
    yunusobod.save(update_fields=["open_weekdays"])
    chilonzor.opens_at, chilonzor.closes_at = time(10), time(2)
    chilonzor.save(update_fields=["opens_at", "closes_at"])
    data = build(shop, staff.owner, DAY - timedelta(days=7))
    assert [branch["open_today"] for branch in data["branches"]] == [True, False]
    assert data["window"] == {
        "start": "2026-10-14T09:00:00+05:00",
        "end": "2026-10-15T00:00:00+05:00",
    }


# The day's edges ----------------------------------------------------------------------------


def test_moments_near_midnight_belong_to_their_local_day(shop, staff, make, chilonzor):
    yesterday = DAY - timedelta(days=1)
    # 23:50 in Tashkent is 18:50 UTC, and 00:20 is 19:20 UTC of the day before: each belongs
    # to its own local day.
    make.stay(staff.ali, chilonzor, local(yesterday, 23, 50), local(yesterday, 23, 58))
    make.stay(staff.vali, chilonzor, local(DAY, 0, 20), local(DAY, 0, 50))
    make.task(staff.ali, chilonzor, local(yesterday, 23, 55), by=staff.manager, title="Late")
    make.task(staff.vali, chilonzor, local(DAY, 0, 5), by=staff.manager, title="Early")

    before = build(shop, staff.owner, yesterday)
    today = build(shop, staff.owner)

    assert [row["person"] for row in before["attendance"]["stays"]] == [staff.ali.pk]
    assert [row["person"] for row in today["attendance"]["stays"]] == [staff.vali.pk]
    assert [task["title"] for task in before["tasks"]["items"]] == ["Late"]
    assert [task["title"] for task in today["tasks"]["items"]] == ["Early"]
    assert today["attendance"]["stays"][0]["in"] == "2026-10-21T00:20:00+05:00"


def test_a_check_in_still_open_after_midnight_shows_on_both_days(shop, staff, make, chilonzor):
    make.stay(staff.ali, chilonzor, local(DAY - timedelta(days=1), 23, 50))
    for day in (DAY - timedelta(days=1), DAY):
        stays = build(shop, staff.owner, day)["attendance"]["stays"]
        assert [row["in"] for row in stays] == ["2026-10-20T23:50:00+05:00"]


def test_a_night_shift_of_the_day_before_carries_into_the_morning(shop, staff, make, yunusobod):
    yesterday = DAY - timedelta(days=1)
    make.shift(staff.sara, yunusobod, local(yesterday, 20), local(DAY, 8))
    make.stay(staff.sara, yunusobod, local(yesterday, 19, 54), local(DAY, 8, 4))
    # A day shift of the day before, over before midnight: not today's.
    make.shift(staff.ali, yunusobod, local(yesterday, 8), local(yesterday, 20))
    make.stay(staff.ali, yunusobod, local(yesterday, 7, 58), local(yesterday, 20, 1))

    data = build(shop, staff.owner)

    assert [row["person"] for row in data["attendance"]["expected"]] == [staff.sara.pk]
    assert [row["person"] for row in data["attendance"]["stays"]] == [staff.sara.pk]
    assert data["attendance"]["stays"][0]["out"] == "2026-10-21T08:04:00+05:00"
    assert data["window"]["start"] == "2026-10-21T00:00:00+05:00"


def test_drafts_open_and_cancelled_shifts_are_not_expected(shop, staff, make, chilonzor):
    make.shift(staff.ali, chilonzor, local(DAY, 8), local(DAY, 20), published_at=None)
    make.shift(staff.vali, chilonzor, local(DAY, 8), local(DAY, 20), status="cancelled")
    make.shift(staff.sara, chilonzor, local(DAY, 9), local(DAY, 18), status="leave")
    assert build(shop, staff.owner)["attendance"]["expected"] == []


# Tasks ----------------------------------------------------------------------------------------


def test_done_late_and_open_tasks(shop, staff, make, chilonzor):
    by = staff.manager
    make.task(staff.ali, chilonzor, local(DAY, 9), by=by, done=local(DAY, 9, 20), title="Late")
    make.task(
        staff.ali,
        chilonzor,
        local(DAY, 12),
        by=by,
        done=local(DAY, 10, 2),
        status=Task.Status.REVIEW,
        title="Waiting",
    )
    make.task(
        staff.ali,
        chilonzor,
        local(DAY, 9, 30),
        by=by,
        status=Task.Status.RETURNED,
        completed_at=local(DAY, 9, 10),
        title="Returned",
    )
    make.task(staff.ali, chilonzor, local(DAY, 11), by=by, title="Open")
    make.task(staff.ali, chilonzor, local(DAY, 11), by=by, title="Off", status="cancelled")
    # Due yesterday but finished today: today's work too; personal to-dos never.
    make.task(
        staff.ali,
        chilonzor,
        local(DAY, 8) - timedelta(days=1),
        by=by,
        done=local(DAY, 8, 30),
        title="Yesterday's",
    )
    make.task(staff.ali, chilonzor, local(DAY, 10), by=staff.ali, title="Mine", kind="personal")
    # Due tomorrow and open: not today's.
    make.task(staff.ali, chilonzor, local(DAY, 10) + timedelta(days=1), by=by, title="Later")

    items = {item["title"]: item for item in build(shop, staff.owner)["tasks"]["items"]}

    assert set(items) == {"Late", "Waiting", "Returned", "Open", "Yesterday's"}
    assert (items["Late"]["done"], items["Late"]["late"]) == ("2026-10-21T09:20:00+05:00", True)
    assert (items["Waiting"]["status"], items["Waiting"]["late"]) == ("review", False)
    assert items["Waiting"]["done"] == "2026-10-21T10:02:00+05:00"
    assert (items["Returned"]["done"], items["Returned"]["late"]) == (None, True)
    assert (items["Open"]["done"], items["Open"]["late"]) == (None, False)  # due 11:00, now 10:30
    assert items["Yesterday's"]["late"] is True


def test_a_task_with_a_photo_says_so(shop, staff, make, chilonzor):
    task = make.task(staff.ali, chilonzor, local(DAY, 9), by=staff.manager, done=local(DAY, 9))
    Task.objects.filter(pk=task.pk).update(proof_photo="proofs/x.webp", proof_text="and words")
    assert build(shop, staff.owner)["tasks"]["items"][0]["proof"] == "photo"


# Readings -------------------------------------------------------------------------------------


def test_points_come_from_routines_before_the_first_reading(shop, staff, make, chilonzor):
    TaskTemplate.objects.create(
        company=shop,
        title="Fridge 1",
        due_time="09:00",
        proof=Proof.READINGS,
        branch=chilonzor,
        readings=[
            {"key": "t", "label": "Muzlatgich 1", "unit": "°C", "min": "2.0", "max": "8.0"},
            {"key": "h", "label": "Namlik", "unit": "%", "min": None, "max": "60"},
        ],
    )
    data = build(shop, staff.owner)
    points = data["readings"]["points"]
    assert [(p["name"], p["min"], p["max"]) for p in points] == [
        ("Muzlatgich 1", 2.0, 8.0),
        ("Namlik", None, 60.0),
    ]
    assert data["readings"]["items"] == []
    # The same fridge read today is the same point.
    task = make.task(staff.ali, chilonzor, local(DAY, 9), by=staff.manager, done=local(DAY, 9))
    make.reading(task, chilonzor, local(DAY, 9, 2), "4.4", by=staff.ali)
    again = build(shop, staff.owner)["readings"]
    assert len(again["points"]) == 2
    assert again["items"][0]["point"] == points[0]["id"]
    assert services.point_id(chilonzor.pk, "Muzlatgich 1", "°C") == points[0]["id"]


# Sales -------------------------------------------------------------------------------------------


def test_sales_are_summed_per_branch_and_quarter_hour(shop, staff, make, chilonzor, yunusobod):
    make.sale(chilonzor, local(DAY, 9, 0), "100.00")
    make.sale(chilonzor, local(DAY, 9, 14), "50.25")
    make.sale(chilonzor, local(DAY, 9, 15), "10.00")
    make.sale(yunusobod, local(DAY, 9, 7), "7.00")
    make.sale(chilonzor, local(DAY, 9, 20), "99.00", voided_at=local(DAY, 9, 30))
    make.sale(chilonzor, local(DAY, 9, 25), "30.00", kind=Sale.Kind.REFUND)
    make.sale(chilonzor, local(DAY, 0, 0), "1.00")  # the first moment of the day
    make.sale(chilonzor, local(DAY, 23, 59), "2.00")
    make.sale(chilonzor, local(DAY, 0, 0) + timedelta(days=1), "3.00")  # tomorrow
    make.sale(chilonzor, local(DAY, 23, 59) - timedelta(days=1), "4.00")  # yesterday

    buckets = build(shop, staff.owner)["sales"]["buckets"]

    assert [(b["at"][11:16], b["branch"], b["amount"], b["count"]) for b in buckets] == [
        ("00:00", chilonzor.pk, "1.00", 1),
        ("09:00", chilonzor.pk, "150.25", 2),
        ("09:00", yunusobod.pk, "7.00", 1),
        ("09:15", chilonzor.pk, "10.00", 1),
        ("23:45", chilonzor.pk, "2.00", 1),
    ]


def test_imported_receipts_count_only_when_sale_lines_come_from_the_till_software(
    shop, staff, make, chilonzor
):
    make.sale(chilonzor, local(DAY, 9, 5), "100.00")
    make.sale(chilonzor, local(DAY, 9, 6), "40.00", source=Sale.Source.IMPORT, external_id="r1")
    assert build(shop, staff.owner)["sales"]["buckets"][0]["amount"] == "100.00"

    settings = sales_conf.get_settings(shop)
    settings.sales_lines = SalesSettings.Lines.IMPORT
    settings.save(update_fields=["sales_lines"])
    assert build(shop, staff.owner)["sales"]["buckets"][0]["amount"] == "40.00"


# People -------------------------------------------------------------------------------------------


def test_pharmacists_count_only_while_hrs_coverage_rule_runs(shop, staff, make, chilonzor):
    make.stay(staff.ali, chilonzor, local(DAY, 8))
    assert {p["id"]: p["pharmacist"] for p in build(shop, staff.owner)["people"]} == {
        staff.ali.pk: False
    }
    shop.features = [*shop.features, "hr"]
    shop.save(update_fields=["features"])
    settings = hr_conf.get_settings(shop)
    settings.coverage_enabled = True
    settings.coverage_needs_documents = False
    settings.save()
    settings.pharmacist_positions.set([staff.pharmacist])
    assert {p["id"]: p["pharmacist"] for p in build(shop, staff.owner)["people"]} == {
        staff.ali.pk: True
    }


def test_names_without_a_last_name_and_photos(shop, staff, make, chilonzor):
    staff.ali.last_name = ""
    staff.ali.save(update_fields=["last_name"])
    staff.ali.user.last_name = ""
    staff.ali.user.photo = "avatars/ali.jpg"
    staff.ali.user.save(update_fields=["last_name", "photo"])
    make.stay(staff.ali, chilonzor, local(DAY, 8))
    person = build(shop, staff.owner)["people"][0]
    assert (person["name"], person["short"], person["initials"]) == ("Ali", "Ali", "A")
    assert person["avatar"].endswith("avatars/ali.jpg")


# Cache and queries ----------------------------------------------------------------------------


def test_the_day_is_cached_per_viewer_for_ten_seconds(shop, staff, make, chilonzor, freeze):
    first = services.live_day(shop, DAY, membership=staff.owner)
    make.stay(staff.ali, chilonzor, local(DAY, 8))
    freeze(NOW + timedelta(seconds=3))
    cached = services.live_day(shop, DAY, membership=staff.owner)
    assert cached["attendance"]["stays"] == first["attendance"]["stays"] == []
    assert cached["now"] == "2026-10-21T10:30:03+05:00"  # the clock is always fresh
    # Another viewer has their own entry, and a narrower one never gets the wider payload.
    assert len(services.live_day(shop, DAY, membership=staff.lead)["attendance"]["stays"]) == 1
    cache.delete(services.cache_key(shop, DAY, membership=staff.owner, branch=None))
    assert len(services.live_day(shop, DAY, membership=staff.owner)["attendance"]["stays"]) == 1


def _busy_company(make, staff, branches, people_per_branch, *, day=DAY):
    """A day at `branches` with `people_per_branch` people each: shifts, check-ins (some late),
    an absence per branch, tasks, readings and sales."""
    made = []
    for branch in branches:
        for index in range(people_per_branch):
            person = staff.make(branch)
            made.append(person)
            make.shift(person, branch, local(day, 8), local(day, 20))
            if index == 0:
                make.away(person, branch, day)
                continue
            make.stay(person, branch, local(day, 7, 50 + index % 9), late_minutes=index % 3)
            task = make.task(
                person,
                branch,
                local(day, 9 + index % 5),
                by=staff.owner,
                done=local(day, 9, index % 50),
            )
            make.reading(
                task,
                branch,
                local(day, 9, index % 50),
                str(4 + index % 6),
                by=person,
                label=f"Muzlatgich {index % 3}",
            )
            make.sale(branch, local(day, 9 + index % 10, index % 60), f"{1000 + index}.00")
    return made


@pytest.fixture
def staffing(staff, shop, member, chilonzor):
    def make_person(branch):
        made = member.registered(shop, "Employee", position=staff.pharmacist, home_branch=branch)
        made.branches.add(branch)
        return made

    staff.make = make_person
    return staff


def test_the_number_of_queries_does_not_grow_with_the_day(shop, staffing, make, chilonzor):
    shop.features = [*shop.features, "hr"]
    shop.save(update_fields=["features"])
    settings = hr_conf.get_settings(shop)
    settings.coverage_enabled = True
    settings.save()
    settings.pharmacist_positions.set([staffing.pharmacist])
    _busy_company(make, staffing, [chilonzor], 2)
    build(shop, staffing.owner)  # settings rows are made on the first read
    with CaptureQueriesContext(connection) as small:
        small_day = build(shop, staffing.owner)

    extra = [
        Branch.objects.create(
            company=shop, name=f"Filial {n}", opens_at=time(8), closes_at=time(20), order=5 + n
        )
        for n in range(4)
    ]
    _busy_company(make, staffing, [chilonzor, *extra], 9)
    with CaptureQueriesContext(connection) as large:
        large_day = build(shop, staffing.owner)

    assert len(large_day["people"]) > 5 * len(small_day["people"])
    assert len(large_day["tasks"]["items"]) > 5 * len(small_day["tasks"]["items"])
    assert len(large.captured_queries) == len(small.captured_queries), [
        query["sql"][:120] for query in large.captured_queries
    ]
    assert len(large.captured_queries) <= 16


def test_the_endpoint_answers_from_the_cache(get_live, staff, make, chilonzor, freeze):
    make.stay(staff.ali, chilonzor, local(DAY, 8))
    get_live(staff.owner)  # builds and caches
    with CaptureQueriesContext(connection) as again:
        response = get_live(staff.owner)
    assert response.status_code == 200
    # Only the sign-in's own reads: the day itself comes from the cache.
    assert len(again.captured_queries) <= 4
    assert response.json()["attendance"]["stays"][0]["person"] == staff.ali.pk
    assert AttendanceRecord.objects.count() == 1


def test_a_task_closed_without_a_completion_moment_is_done_when_confirmed(
    shop, staff, make, chilonzor
):
    make.task(
        staff.ali, chilonzor, local(DAY, 9), by=staff.manager, status=Task.Status.DONE,
        confirmed_at=local(DAY, 9, 40), title="Closed",
    )  # fmt: skip
    make.task(
        staff.ali, chilonzor, local(DAY, 9) - timedelta(days=2), by=staff.manager,
        status=Task.Status.DONE, confirmed_at=local(DAY, 8, 15), title="Closed today",
    )  # fmt: skip
    items = {item["title"]: item for item in build(shop, staff.owner)["tasks"]["items"]}
    assert items["Closed"]["done"] == "2026-10-21T09:40:00+05:00"
    assert items["Closed"]["late"] is True
    assert items["Closed today"]["done"] == "2026-10-21T08:15:00+05:00"


def test_a_readings_routine_for_the_whole_company_makes_no_point_of_its_own(shop, staff):
    TaskTemplate.objects.create(
        company=shop,
        title="Every fridge",
        due_time="09:00",
        proof=Proof.READINGS,
        readings=[{"key": "t", "label": "Muzlatgich", "unit": "°C", "min": "2", "max": "8"}],
    )
    assert build(shop, staff.owner)["readings"] is None


def test_a_quiet_today_keeps_the_usual_window_around_now(shop, staff):
    Branch.objects.filter(company=shop).update(opens_at=None, closes_at=None)
    window = build(shop, staff.owner)["window"]  # 10:30, nothing at all yet
    assert window == {"start": "2026-10-21T07:00:00+05:00", "end": "2026-10-21T21:00:00+05:00"}
    late = services.build_day(shop, DAY, membership=staff.owner, now=local(DAY, 22, 10))
    assert late["window"] == {
        "start": "2026-10-21T07:00:00+05:00",
        "end": "2026-10-21T23:00:00+05:00",
    }
