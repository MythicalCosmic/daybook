"""The live day ("Jonli"): one company-local day of a company in one payload, which the
dashboard's live board draws and replays moment by moment on its own.

Contract other packages call:

    build_day(company, day, *, membership, branch=None, now=None) -> dict     (fresh)
    live_day(company, day, *, membership, branch=None, now=None) -> dict      (cached 10 s)

Times are ISO 8601 in the company's time zone, money is a decimal string, ids are integers;
every list is sorted by its time field and an empty one is `[]`.

**Who sees what.** A section is None while the company has its module off or `membership`
lacks the permission its own pages ask for: attendance needs `attendance.view` and the
attendance module; tasks and readings `tasks.view_all` (readings is also None while the
company has no readings routine and nothing was measured that day); sales `sales.view` and the
sales module. The branch scope is the one of every owner page (`apps.members.scope`): rows of
other branches never come, rows without a branch only for someone who sees every branch, and
`branch` narrows it all to one branch.

**What the rows mean.**

- `expected`: published planned shifts of the day (`WorkShift.objects.working()`), plus a night
  shift of the day before that runs past midnight.
- `stays`: check-ins of the day (open, closed, closed automatically), plus one of the day
  before still open or closed after midnight (a night at a 24-hour pharmacy). `late_min` is the
  record's own `late_minutes`, as attendance worked it out.
- `absent`: the day's absent and excused records.
- `tasks`: shared work (routine runs and assigned tasks; personal to-dos never) due that day or
  finished that day, cancelled ones left out, through the task visibility filters other apps
  register. **`done` is `completed_at` while the task counts as finished** (done, or handed in
  and waiting for a check: what the activity stream calls "Finished"; `confirmed_at` for one
  closed without a completion moment); a task sent back is open again and has no `done`.
  `late`: finished after its due moment, or still open past it now. `proof`: what the task
  carries: its photo, its text report, or the readings it was finished with.
- `readings`: storage readings (`tasks.TaskReading`) taken that day. A point is one thing
  measured at one branch (the reading's label and unit, "Fridge 1 temperature"), gathered from
  the readings and from the active readings routines, so a fridge shows before its first
  reading. Its id is a stable number made from the branch, label and unit; `min`/`max` are
  those of its latest reading that day, else the routine's.
- `sales`: receipts that are not void (refunds left out) per branch and quarter hour, summed
  in SQL. Receipts imported from the cash-register software when the company takes its sale
  lines from there, else the receipts entered in Daybook: never both, so nothing counts twice.

**Window**: the part of the day worth drawing: from the earliest opening or first event less
30 minutes, rounded down to the hour, to the latest closing or last event plus 30 minutes,
rounded up. The whole day when a branch shown is open around the clock; 07:00 to 21:00 on a
day with no hours and nothing at all. Today it always holds the current moment too.

The number of queries does not grow with the people, tasks or branches.
"""

from __future__ import annotations

import zlib
from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db.models import BooleanField, Count, DateTimeField, ExpressionWrapper, Func, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.attendance import clock
from apps.attendance.models import AttendanceRecord, WorkShift
from apps.companies.models import Branch, Company, Feature
from apps.hr import conf as hr_conf
from apps.hr.queries import Qualifier
from apps.members import scope
from apps.members.models import Membership
from apps.members.permissions import Perm
from apps.sales import conf as sales_conf
from apps.sales.models import Sale, SalesSettings
from apps.tasks import visibility
from apps.tasks.models import Proof, Task, TaskReading, TaskTemplate

# The pulse keys whose versions tell an open live board to fetch the day again: check-ins and
# outs (Face ID's too), absences and records; planned shifts; any task saved and readings taken;
# readings routines; receipts entered or imported; branches.
PULSE_KEYS = (
    "attendance.board",
    "attendance.roster",
    "tasks.tasks",
    "tasks.routines",
    "sales.entries",
    "sales.lines",
    "companies.branches",
)
CACHE_SECONDS = 10
MAX_DAYS_BACK = 400
PAD = timedelta(minutes=30)
QUARTER = timedelta(minutes=15)
# A day with no opening hours and nothing that happened.
QUIET_DAY = (time(8, 0), time(20, 0))

SHARED = (Task.Kind.DAILY, Task.Kind.ASSIGNED)
FINISHED = (Task.Status.DONE, Task.Status.REVIEW)
ATTENDED = AttendanceRecord.ATTENDED
AWAY = (AttendanceRecord.Status.ABSENT, AttendanceRecord.Status.EXCUSED)


class QuarterHour(Func):
    """The quarter hour a moment falls in (`date_bin`, aligned on UTC quarters, which are the
    company's own quarters in every time zone there is)."""

    template = "date_bin('15 minutes', %(expressions)s, TIMESTAMPTZ '2000-01-01 00:00:00+00')"
    output_field = DateTimeField()


# Entry points ------------------------------------------------------------------------------


def live_day(
    company: Company,
    day: date,
    *,
    membership: Membership,
    branch: Branch | None = None,
    now: datetime | None = None,
) -> dict:
    """`build_day`, kept for `CACHE_SECONDS` per company, day, branch and viewer (the viewer
    decides the scope, the sections and the tasks the visibility filters let through), so a
    wall of open screens costs one build. `now` is always fresh."""
    now = now or timezone.now()
    key = cache_key(company, day, membership=membership, branch=branch)
    payload = cache.get(key)
    if payload is None:
        payload = build_day(company, day, membership=membership, branch=branch, now=now)
        cache.set(key, payload, CACHE_SECONDS)
    return payload | {"now": iso(company, now)}


def cache_key(company: Company, day: date, *, membership: Membership, branch: Branch | None) -> str:
    return f"live:{company.pk}:{day.isoformat()}:{branch.pk if branch else 0}:{membership.pk}"


def build_day(
    company: Company,
    day: date,
    *,
    membership: Membership,
    branch: Branch | None = None,
    now: datetime | None = None,
) -> dict:
    now = now or timezone.now()
    viewer = scope.branch_ids(membership)
    ids = [branch.pk] if branch is not None else viewer
    start = clock.at(company, day, time.min)
    end = clock.at(company, day + timedelta(days=1), time.min)
    branches = _branches(company, ids)

    attendance = (
        _attendance(company, day, start, ids)
        if company.has_feature(Feature.ATTENDANCE) and membership.has_perm(Perm.ATTENDANCE_VIEW)
        else None
    )
    may_see_tasks = membership.has_perm(Perm.TASKS_VIEW_ALL)
    tasks = _tasks(company, start, end, ids, membership, now) if may_see_tasks else None
    readings = _readings(company, start, end, ids, branches) if may_see_tasks else None
    sales = (
        _sales(company, start, end, ids)
        if company.has_feature(Feature.SALES) and membership.has_perm(Perm.SALES_VIEW)
        else None
    )

    mentioned = set()
    moments: list[datetime] = []
    if attendance is not None:
        for row in attendance["expected"]:
            mentioned.add(row["person"])
            moments += [row["start"], row["end"]]
        for row in attendance["stays"]:
            mentioned.add(row["person"])
            moments += [row["in"], row["out"]]
        mentioned.update(row["person"] for row in attendance["absent"])
    if tasks is not None:
        for row in tasks["items"]:
            mentioned.add(row["person"])
            moments += [row["due"], row["done"]]
    if readings is not None:
        for row in readings["items"]:
            mentioned.add(row["person"])
            moments.append(row["at"])
    if sales is not None:
        for row in sales["buckets"]:
            moments += [row["at"], row["at"] + QUARTER]

    is_today = day == clock.today(company, now)
    first, last = _window(
        company, day, start, end, branches, moments, now=now if is_today else None
    )
    mentioned.discard(None)
    return _as_json(
        company,
        {
            "date": day.isoformat(),
            "is_today": is_today,
            "now": now,
            "timezone": company.timezone,
            "window": {"start": first, "end": last},
            "company": {"id": company.pk, "name": company.name},
            "branches": [_branch(each, day) for each in branches],
            "people": _people(company, mentioned, day),
            "attendance": attendance,
            "tasks": tasks,
            "readings": readings,
            "sales": sales,
        },
    )


def iso(company: Company, moment: datetime | None) -> str | None:
    if moment is None:
        return None
    return clock.local(company, moment).isoformat(timespec="seconds")


# Branches and the window -------------------------------------------------------------------


def _branches(company: Company, ids: list[int] | None) -> list[Branch]:
    branches = Branch.objects.filter(company=company, is_active=True)
    if ids is not None:
        branches = branches.filter(pk__in=ids)
    return list(branches.order_by("order", "name", "pk"))


def _open_on(branch: Branch, day: date) -> bool:
    return branch.open_24h or day.weekday() in (branch.open_weekdays or [])


def _branch(branch: Branch, day: date) -> dict:
    def hhmm(value: time | None) -> str | None:
        return value.strftime("%H:%M") if value else None

    return {
        "id": branch.pk,
        "name": branch.name,
        "code": branch.code,
        "kind": branch.kind,
        "opens_at": hhmm(branch.opens_at),
        "closes_at": hhmm(branch.closes_at),
        "open_24h": branch.open_24h,
        "open_today": _open_on(branch, day),
        "address": branch.address,
        "lat": float(branch.latitude) if branch.latitude is not None else None,
        "lng": float(branch.longitude) if branch.longitude is not None else None,
    }


def _window(
    company: Company,
    day: date,
    start: datetime,
    end: datetime,
    branches: list[Branch],
    moments: Iterable[datetime | None],
    *,
    now: datetime | None = None,
) -> tuple[datetime, datetime]:
    """The part of the day worth drawing; `now` (today only) is always inside it."""
    if any(branch.open_24h for branch in branches):
        return start, end
    opens, closes = [], []
    for branch in branches:
        if branch.opens_at is None or branch.closes_at is None or not _open_on(branch, day):
            continue
        opens_at = clock.at(company, day, branch.opens_at)
        closes_at = clock.at(company, day, branch.closes_at)
        opens.append(opens_at)
        # Closing after midnight: the day is drawn to its end.
        closes.append(closes_at if closes_at > opens_at else end)
    inside = [min(max(moment, start), end) for moment in moments if moment is not None]
    first = min(opens + inside, default=None)
    last = max(closes + inside, default=None)
    if first is None or last is None:
        first, last = clock.at(company, day, QUIET_DAY[0]), clock.at(company, day, QUIET_DAY[1])
    if now is not None:
        first, last = min(first, now), max(last, now)
    first = _floor_hour(company, first - PAD)
    last = _ceil_hour(company, last + PAD)
    return max(first, start), min(last, end)


def _floor_hour(company: Company, moment: datetime) -> datetime:
    return clock.local(company, moment).replace(minute=0, second=0, microsecond=0)


def _ceil_hour(company: Company, moment: datetime) -> datetime:
    floor = _floor_hour(company, moment)
    return floor if floor == moment else floor + timedelta(hours=1)


# People ------------------------------------------------------------------------------------


def _people(company: Company, ids: set[int], day: date) -> list[dict]:
    members = list(
        Membership.objects.for_company(company)
        .filter(pk__in=ids)
        .select_related("user", "position")
    )
    pharmacists = _pharmacists(company, [member.pk for member in members], day)
    rows = [_person(member, member.pk in pharmacists) for member in members]
    return sorted(rows, key=lambda row: (row["name"].casefold(), row["id"]))


def _pharmacists(company: Company, ids: list[int], day: date) -> set[int]:
    """Who counts as a qualified pharmacist on duty that day under HR's coverage rule (nobody
    while the rule doesn't run: HR off, the rule off, or no pharmacist positions chosen)."""
    if not ids:
        return set()
    settings = hr_conf.coverage_settings(company)
    if settings is None:
        return set()
    qualifier = Qualifier(company, ids, settings=settings)
    return {member_id for member_id in ids if qualifier.counts(member_id, day)}


def _person(member: Membership, pharmacist: bool) -> dict:
    user = member.user
    first = (member.first_name or user.first_name or "").strip()
    last = (member.last_name or user.last_name or "").strip()
    name = f"{first} {last}".strip() or str(user)
    words = name.split()
    initials = "".join(word[0] for word in words[:2]).upper() or "?"
    photo = user.photo
    return {
        "id": member.pk,
        "name": name,
        "short": f"{first} {last[0]}." if first and last else name,
        "initials": initials,
        "position": member.position.name if member.position_id else None,
        "pharmacist": pharmacist,
        "avatar": photo.url if photo else None,
    }


# Attendance --------------------------------------------------------------------------------


def _attendance(company: Company, day: date, start: datetime, ids: list[int] | None) -> dict:
    yesterday = day - timedelta(days=1)
    shifts = scope.restrict(
        WorkShift.objects.working()
        .filter(company=company)
        .filter(Q(date=day) | Q(date=yesterday, ends_at__gt=start)),
        ids,
    )
    expected = [
        {
            "person": row["membership_id"],
            "branch": row["branch_id"],
            "start": row["starts_at"],
            "end": row["ends_at"],
        }
        for row in shifts.order_by("starts_at", "pk").values(
            "membership_id", "branch_id", "starts_at", "ends_at"
        )
    ]
    records = scope.restrict(
        AttendanceRecord.objects.filter(company=company).filter(
            Q(date=day, status__in=(*ATTENDED, *AWAY))
            | Q(date=yesterday, status=AttendanceRecord.Status.OPEN)
            | Q(date=yesterday, status__in=ATTENDED, check_out_at__gt=start)
        ),
        ids,
    ).values(
        "pk",
        "membership_id",
        "branch_id",
        "date",
        "status",
        "check_in_at",
        "check_out_at",
        "in_source",
        "late_minutes",
    )
    stays, absent = [], []
    for row in records.order_by("check_in_at", "pk"):
        if row["status"] in AWAY:
            absent.append(
                {
                    "person": row["membership_id"],
                    "branch": row["branch_id"],
                    "status": row["status"],
                }
            )
        elif row["check_in_at"] is not None:
            stays.append(
                {
                    "id": row["pk"],
                    "person": row["membership_id"],
                    "branch": row["branch_id"],
                    "in": row["check_in_at"],
                    "out": row["check_out_at"],
                    "source": row["in_source"] or None,
                    "late_min": row["late_minutes"],
                    "status": row["status"],
                }
            )
    return {"expected": expected, "stays": stays, "absent": absent}


# Tasks -------------------------------------------------------------------------------------


def _tasks(
    company: Company,
    start: datetime,
    end: datetime,
    ids: list[int] | None,
    membership: Membership,
    now: datetime,
) -> dict:
    tasks = (
        Task.objects.for_company(company)
        .filter(kind__in=SHARED)
        .exclude(status=Task.Status.CANCELLED)
        .annotate(finished_at=Coalesce("completed_at", "confirmed_at"))
        .filter(
            Q(due_at__gte=start, due_at__lt=end)
            | Q(status__in=FINISHED, finished_at__gte=start, finished_at__lt=end)
        )
    )
    if ids is not None:
        tasks = tasks.filter(branch_id__in=ids)
    tasks = visibility.apply_filters(tasks, membership)
    rows = tasks.annotate(
        has_photo=ExpressionWrapper(~Q(proof_photo=""), output_field=BooleanField()),
        has_text=ExpressionWrapper(~Q(proof_text=""), output_field=BooleanField()),
    ).values(
        "pk",
        "title",
        "branch_id",
        "assignee_id",
        "due_at",
        "finished_at",
        "status",
        "proof",
        "has_photo",
        "has_text",
    )
    items = []
    for row in rows.order_by("due_at", "finished_at", "pk"):
        finished = row["status"] in FINISHED
        done = row["finished_at"] if finished else None
        due = row["due_at"]
        if due is None:
            late = False
        elif finished:
            late = done is not None and done > due
        else:
            late = due < now
        items.append(
            {
                "id": row["pk"],
                "title": row["title"],
                "branch": row["branch_id"],
                "person": row["assignee_id"],
                "due": due,
                "done": done,
                "status": row["status"],
                "late": late,
                "proof": _proof(row, finished),
            }
        )
    items.sort(key=lambda item: (item["due"] or item["done"] or end, item["id"]))
    return {"items": items}


def _proof(row: dict, finished: bool) -> str | None:
    if row["has_photo"]:
        return "photo"
    if row["has_text"]:
        return "text"
    if finished and row["proof"] == Proof.READINGS:
        return "reading"
    return None


# Readings ----------------------------------------------------------------------------------


def point_id(branch_id: int | None, name: str, unit: str) -> int:
    """A stable id for one thing measured at one branch, the same every day."""
    return zlib.crc32(f"{branch_id or 0}|{name}|{unit}".encode()) & 0x7FFFFFFF


def _number(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(Decimal(str(value)))
    except ArithmeticError:
        return None


def _readings(
    company: Company,
    start: datetime,
    end: datetime,
    ids: list[int] | None,
    branches: list[Branch],
) -> dict | None:
    taken = TaskReading.objects.for_company(company).filter(
        recorded_at__gte=start, recorded_at__lt=end
    )
    routines = TaskTemplate.objects.for_company(company).filter(
        proof=Proof.READINGS, personal=False, onboarding=False, is_active=True
    )
    if ids is not None:
        taken = taken.filter(branch_id__in=ids)
        routines = routines.filter(branch_id__in=ids)
    points: dict[int, dict] = {}
    # A routine for the whole company has no place of its own: its readings carry the branch.
    for routine in (
        routines.filter(branch__isnull=False).order_by("pk").values("branch_id", "readings")
    ):
        for spec in routine["readings"] or []:
            name, unit = str(spec.get("label") or ""), str(spec.get("unit") or "")
            key = point_id(routine["branch_id"], name, unit)
            points.setdefault(
                key,
                {
                    "id": key,
                    "name": name,
                    "branch": routine["branch_id"],
                    "unit": unit,
                    "min": _number(spec.get("min")),
                    "max": _number(spec.get("max")),
                },
            )
    items = []
    for row in taken.order_by("recorded_at", "pk").values(
        "branch_id",
        "label",
        "unit",
        "value",
        "min",
        "max",
        "in_range",
        "recorded_at",
        "recorded_by_id",
    ):
        key = point_id(row["branch_id"], row["label"], row["unit"])
        # The latest reading's range is the one that applied that day.
        points[key] = {
            "id": key,
            "name": row["label"],
            "branch": row["branch_id"],
            "unit": row["unit"],
            "min": _number(row["min"]),
            "max": _number(row["max"]),
        }
        items.append(
            {
                "point": key,
                "at": row["recorded_at"],
                "value": _number(row["value"]),
                "ok": row["in_range"],
                "person": row["recorded_by_id"],
            }
        )
    if not points:
        return None
    order = {branch.pk: index for index, branch in enumerate(branches)}
    listed = sorted(
        points.values(),
        key=lambda point: (order.get(point["branch"], len(order)), point["name"].casefold()),
    )
    return {"points": listed, "items": items}


# Sales -------------------------------------------------------------------------------------


def _sales(company: Company, start: datetime, end: datetime, ids: list[int] | None) -> dict:
    receipts = Sale.objects.filter(
        company=company,
        kind=Sale.Kind.SALE,
        voided_at__isnull=True,
        sold_at__gte=start,
        sold_at__lt=end,
    )
    if sales_conf.get_settings(company).sales_lines == SalesSettings.Lines.IMPORT:
        receipts = receipts.imported()
    else:
        receipts = receipts.money()
    if ids is not None:
        receipts = receipts.filter(branch_id__in=ids)
    buckets = (
        receipts.annotate(at=QuarterHour("sold_at"))
        .values("branch_id", "at")
        .annotate(amount=Sum("total"), count=Count("pk"))
        .order_by("at", "branch_id")
    )
    return {
        "currency": company.base_currency,
        "buckets": [
            {
                "branch": row["branch_id"],
                "at": row["at"],
                "amount": f"{row['amount']:.2f}",
                "count": row["count"],
            }
            for row in buckets
        ],
    }


# JSON --------------------------------------------------------------------------------------


def _as_json(company: Company, value):
    """Moments as ISO 8601 in the company's zone, to the second; the rest as it is."""
    if isinstance(value, datetime):
        return iso(company, value)
    if isinstance(value, dict):
        return {key: _as_json(company, item) for key, item in value.items()}
    if isinstance(value, list):
        return [_as_json(company, item) for item in value]
    return value
