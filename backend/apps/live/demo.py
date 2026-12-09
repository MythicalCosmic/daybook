"""Demo data of the live board (apps/core/demo_plan.py): what makes Demo Dorixona's yesterday and
today look like a real day when it is drawn moment by moment. It runs after every other demo
and only touches what they made for those two days, so the story stays theirs.

- `seed`, yesterday: two people who don't run a till came in late (their check-in moved, and
  attendance's own rules count the minutes); the office's accountant, with no till and no task
  that day, was absent; and one evening fridge reading at Chilonzor was out of range, with its
  note and the recheck half an hour later back in range.
- `finish` (after the sales demo's import of yesterday's file): receipts through the day from
  the cash-register program for each pharmacy and business day of yesterday and today that no
  import has brought yet, up to now: busier in the morning and the evening, quieter at night at
  the 24-hour pharmacy. They are line facts like every imported receipt (no money, no stock).

Deterministic for a company and day (its own random generator), and only up to the build time.
"""

from __future__ import annotations

import random
from datetime import time, timedelta
from decimal import Decimal

from apps.attendance import conf as attendance_conf
from apps.attendance import rules
from apps.attendance.models import AttendanceRecord
from apps.companies.models import BranchKind
from apps.core import demo_plan
from apps.sales.days import business_day
from apps.sales.demo_lines import PAYMENTS
from apps.sales.models import CashShift, Sale, SalesSettings
from apps.tasks.models import Task, TaskReading

# Receipts an hour, by the hour of the day, at a pharmacy open then (a 24-hour one at night).
HOURLY = {
    0: 1.2, 1: 0.8, 2: 0.6, 3: 0.5, 4: 0.4, 5: 0.5, 6: 1.0, 7: 3.0, 8: 7.0, 9: 11.0, 10: 13.0,
    11: 13.0, 12: 11.0, 13: 10.0, 14: 9.0, 15: 9.0, 16: 11.0, 17: 14.0, 18: 16.0, 19: 14.0,
    20: 10.0, 21: 6.0, 22: 3.0, 23: 2.0,
}  # fmt: skip
BASKETS = (  # so‘m: (low, high, share), about 64 000 a receipt on average
    (6_000, 45_000, 0.63),
    (45_000, 140_000, 0.30),
    (140_000, 420_000, 0.07),
)
LATE = ((17, "otabek"), (12, "malika"))  # minutes late, preferred people
EXCURSION = (Decimal("9.30"), Decimal("6.10"), timedelta(minutes=35))
EXCURSION_NOTE = "Muzlatgich eshigi to‘liq yopilmagan ekan: yopildi, vaksinalar tekshirildi."


def seed(company, people, now) -> None:
    """Add demo rows to `company`. `people` maps owner, manager, worker, madina, jasur
    and nigora to their memberships."""
    story = demo_plan.Plan(company, people, now)
    yesterday = story.day(-1)
    _late_and_absent(company, story, yesterday, now)
    _excursion(company, story, yesterday, now)


def finish(company, people, now) -> None:
    story = demo_plan.Plan(company, people, now)
    if not SalesSettings.objects.filter(
        company=company, sales_lines=SalesSettings.Lines.IMPORT
    ).exists():
        return
    rng = random.Random(f"live:{company.pk}:{story.today.isoformat()}")
    for day in (story.day(-1), story.today):
        for branch in company.branches.filter(is_active=True, kind=BranchKind.PHARMACY):
            _receipts(company, story, branch, day, now, rng)


# Attendance -------------------------------------------------------------------------------


def _late_and_absent(company, story, day, now) -> None:
    records = list(
        AttendanceRecord.objects.filter(
            company=company,
            date=day,
            status__in=AttendanceRecord.ATTENDED,
            shift__isnull=False,
            check_in_at__isnull=False,
        ).select_related("shift", "membership__position", "membership__user")
    )
    if not records:
        return
    keys = {member.pk: key for key, member in story.members().items()}
    tills = set(
        CashShift.objects.filter(company=company, business_day=day).values_list(
            "cashier_id", flat=True
        )
    )
    start, end = story.at(day, time.min), story.at(day + timedelta(days=1), time.min)
    finished = {}
    for member_id, done in Task.objects.filter(
        company=company, completed_at__gte=start, completed_at__lt=end
    ).values_list("assignee_id", "completed_at"):
        finished[member_id] = min(done, finished.get(member_id, done))
    settings = attendance_conf.get_settings(company)

    def free(record) -> bool:
        """Runs no till that day: moving their arrival changes nobody else's story."""
        return record.membership_id not in tills

    # Two late arrivals: the preferred people when they worked, else others who opened no till.
    order = {key: index for index, (_minutes, key) in enumerate(LATE)}
    candidates = sorted(
        (
            record
            for record in records
            if free(record) and story.local(record.shift.starts_at).hour < 12
        ),
        key=lambda record: (order.get(keys.get(record.membership_id), 9), record.pk),
    )
    lateness = [minutes for minutes, _key in LATE]
    made_late = []
    for record in candidates:
        if not lateness:
            break
        arrive = record.shift.starts_at + timedelta(minutes=lateness[0])
        first_done = finished.get(record.membership_id)
        if arrive >= now or (first_done is not None and first_done < arrive):
            continue  # they finished work before then: someone else comes late
        lateness.pop(0)
        record.check_in_at = arrive
        rules.compute(record, settings)
        record.save()
        made_late.append(record.pk)

    # One absence: someone outside the pharmacist positions, with no till and no task that day.
    for record in sorted(records, key=lambda record: record.membership.full_name):
        position = record.membership.position
        if (
            record.pk in made_late
            or not free(record)
            or record.membership_id in finished
            or (position is not None and position.name in demo_plan.QUALIFIED)
            or record.shift.ends_at > now
        ):
            continue
        record.status = AttendanceRecord.Status.ABSENT
        record.check_in_at = record.check_out_at = None
        record.in_source = record.out_source = ""
        record.in_lat = record.in_lng = record.out_lat = record.out_lng = None
        record.in_accuracy_m = record.out_accuracy_m = None
        record.in_distance_m = record.out_distance_m = None
        record.flags = []
        record.overtime_status = AttendanceRecord.Overtime.NONE
        rules.compute(record, settings)
        record.save()
        break


# Storage readings --------------------------------------------------------------------------


def _excursion(company, story, day, now) -> None:
    """An evening fridge reading out of range, its note, and the recheck back in range."""
    start, end = story.at(day, time(15, 0)), story.at(day + timedelta(days=1), time.min)
    reading = (
        TaskReading.objects.filter(
            company=company,
            recorded_at__gte=start,
            recorded_at__lt=end,
            is_recheck=False,
            min=Decimal("2.00"),
            max=Decimal("8.00"),
        )
        .order_by("branch__order", "recorded_at", "pk")
        .first()
    )
    value, recheck, after = EXCURSION
    if reading is None or reading.recorded_at + after >= now:
        return
    reading.value, reading.in_range, reading.note = value, False, EXCURSION_NOTE
    reading.save(update_fields=["value", "in_range", "note", "updated_at"])
    TaskReading.objects.create(
        company=company,
        task_id=reading.task_id,
        template_id=reading.template_id,
        branch_id=reading.branch_id,
        key=reading.key,
        label=reading.label,
        unit=reading.unit,
        value=recheck,
        min=reading.min,
        max=reading.max,
        in_range=True,
        is_recheck=True,
        recorded_by_id=reading.recorded_by_id,
        recorded_at=reading.recorded_at + after,
    )


# Receipts ----------------------------------------------------------------------------------


def _receipts(company, story, branch, day, now, rng: random.Random) -> int:
    """Receipts of `branch` on business `day` up to `now`, unless an import brought them."""
    if Sale.objects.imported().filter(branch=branch, business_day=day).exists():
        return 0
    ends_at = SalesSettings.objects.get(company=company).business_day_ends_at
    first = story.at(day, ends_at)
    rows = []
    for hour in range(24):
        opened = first + timedelta(hours=hour)
        clock = story.local(opened).time()
        if not branch.open_24h and not _open_at(branch, clock):
            continue
        rate = HOURLY[clock.hour]
        count = max(0, round(rng.gauss(rate, rate**0.5)))
        for minute in sorted(rng.randrange(60) for _ in range(count)):
            sold_at = opened + timedelta(minutes=minute, seconds=rng.randrange(60))
            if sold_at >= now:
                break
            rows.append(sold_at)
    sales = [
        Sale(
            company=company,
            branch=branch,
            sold_at=sold_at,
            business_day=business_day(company, sold_at, ends_at=ends_at),
            kind=Sale.Kind.SALE,
            number=str(number),
            total=_basket(rng),
            source=Sale.Source.IMPORT,
            payment_label=rng.choices(
                [name for name, _share in PAYMENTS], [share for _name, share in PAYMENTS]
            )[0],
        )
        for number, sold_at in enumerate(rows, start=1)
    ]
    Sale.objects.bulk_create(sales, batch_size=1000)
    return len(sales)


def _open_at(branch, clock: time) -> bool:
    opens, closes = branch.opens_at or time(8, 0), branch.closes_at or time(22, 0)
    if closes <= opens:  # past midnight
        return clock >= opens or clock < closes
    return opens <= clock < closes


def _basket(rng: random.Random) -> Decimal:
    low, high, _share = rng.choices(BASKETS, [share for _low, _high, share in BASKETS])[0]
    return Decimal(rng.randrange(low, high, 100)).quantize(Decimal("0.01"))
