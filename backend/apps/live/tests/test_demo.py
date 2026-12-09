"""The live board's demo layer (`apps.live.demo`): yesterday gets late arrivals, an absence and
a fridge excursion with its recheck; yesterday and today get the till program's receipts up to
the build time, unless an import brought them."""

from datetime import time, timedelta

import pytest

from apps.attendance.models import AttendanceRecord
from apps.live import demo, services
from apps.live.tests.conftest import DAY, NOW, local
from apps.sales import conf as sales_conf
from apps.sales.models import Sale, SalesSettings
from apps.tasks.models import TaskReading

pytestmark = pytest.mark.django_db
YESTERDAY = DAY - timedelta(days=1)


@pytest.fixture
def yesterday(make, staff, chilonzor, yunusobod):
    """Ali, Vali (Chilonzor) and Sara (Yunusobod) worked 09:00 to 18:00 yesterday and came on
    time; the fridge at Chilonzor was read in the morning and the evening."""
    for person, branch in (
        (staff.ali, chilonzor),
        (staff.vali, chilonzor),
        (staff.sara, yunusobod),
    ):
        shift = make.shift(person, branch, local(YESTERDAY, 9), local(YESTERDAY, 18))
        make.stay(person, branch, local(YESTERDAY, 8, 52), local(YESTERDAY, 18, 3), shift=shift)
    fridge = make.task(
        staff.ali, chilonzor, local(YESTERDAY, 9), by=staff.manager, done=local(YESTERDAY, 20),
        proof="readings",
    )  # fmt: skip
    make.reading(fridge, chilonzor, local(YESTERDAY, 9, 5), "5.0", by=staff.ali)
    make.reading(fridge, chilonzor, local(YESTERDAY, 19, 45), "4.8", by=staff.ali)
    return fridge


def test_yesterday_gets_late_arrivals_an_absence_and_an_excursion(shop, staff, yesterday):
    demo.seed(shop, {}, NOW)

    records = {
        record.membership_id: record
        for record in AttendanceRecord.objects.filter(company=shop, date=YESTERDAY)
    }
    late = sorted(record.late_minutes for record in records.values() if record.is_late)
    assert late == [12, 17]
    away = [record for record in records.values() if record.status == "absent"]
    assert [record.membership_id for record in away] == [staff.sara.pk]
    assert (away[0].check_in_at, away[0].branch_id) == (None, records[staff.sara.pk].branch_id)

    readings = list(TaskReading.objects.filter(company=shop).order_by("recorded_at"))
    assert [(str(r.value), r.in_range, r.is_recheck) for r in readings] == [
        ("5.00", True, False),
        ("9.30", False, False),
        ("6.10", True, True),
    ]
    assert readings[1].note
    assert readings[2].recorded_at == local(YESTERDAY, 20, 20)

    day = services.build_day(shop, YESTERDAY, membership=staff.owner, now=NOW)
    assert len(day["attendance"]["absent"]) == 1
    assert sum(1 for stay in day["attendance"]["stays"] if stay["late_min"]) == 2
    assert [item["ok"] for item in day["readings"]["items"]] == [True, False, True]


def test_a_person_who_finished_work_before_the_late_arrival_keeps_their_time(
    shop, staff, make, yesterday, chilonzor
):
    # Ali finished a task at 09:05: he can't have come at 09:17.
    make.task(staff.ali, chilonzor, local(YESTERDAY, 10), by=staff.manager,
              done=local(YESTERDAY, 9, 5))  # fmt: skip
    demo.seed(shop, {}, NOW)
    ali = AttendanceRecord.objects.get(membership=staff.ali, date=YESTERDAY)
    assert (ali.check_in_at, ali.is_late) == (local(YESTERDAY, 8, 52), False)
    # The two late arrivals go to the next people instead.
    late = AttendanceRecord.objects.filter(date=YESTERDAY, is_late=True)
    assert sorted(late.values_list("membership_id", flat=True)) == sorted(
        [staff.vali.pk, staff.sara.pk]
    )


def test_receipts_come_through_the_day_up_to_now(shop, staff, chilonzor, yunusobod):
    settings = sales_conf.get_settings(shop)
    settings.sales_lines = SalesSettings.Lines.IMPORT
    settings.save(update_fields=["sales_lines"])
    yunusobod.open_24h = True
    yunusobod.save(update_fields=["open_24h"])

    demo.finish(shop, {}, NOW)

    receipts = Sale.objects.filter(company=shop)
    assert receipts.exists()
    assert not receipts.filter(sold_at__gte=NOW).exists()
    assert set(receipts.values_list("source", flat=True)) == {Sale.Source.IMPORT}
    chilonzor_hours = {
        moment.astimezone(NOW.tzinfo).time()
        for moment in receipts.filter(branch=chilonzor).values_list("sold_at", flat=True)
    }
    assert min(chilonzor_hours) >= time(8) and max(chilonzor_hours) < time(22)
    # Yesterday's whole business day, and today's up to now (the 24-hour one at night too).
    assert receipts.filter(branch=chilonzor, business_day=YESTERDAY).count() > 100
    assert receipts.filter(branch=chilonzor, business_day=DAY).count() > 10
    night = receipts.filter(
        branch=yunusobod, sold_at__gte=local(YESTERDAY, 22), sold_at__lt=local(DAY, 7)
    )
    assert night.exists()

    today = services.build_day(shop, DAY, membership=staff.owner, now=NOW)
    buckets = today["sales"]["buckets"]
    assert {bucket["branch"] for bucket in buckets} == {chilonzor.pk, yunusobod.pk}
    assert max(bucket["at"] for bucket in buckets) <= "2026-10-21T10:30:00+05:00"

    # Imported days are left alone, and a second run adds nothing.
    count = receipts.count()
    demo.finish(shop, {}, NOW)
    assert Sale.objects.filter(company=shop).count() == count


def test_no_receipts_while_sale_lines_dont_come_from_the_till_program(shop, staff):
    demo.finish(shop, {}, NOW)
    assert not Sale.objects.filter(company=shop).exists()
