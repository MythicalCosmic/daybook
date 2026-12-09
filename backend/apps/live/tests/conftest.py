"""Fixtures of the live day tests: "Shifo" with two pharmacies (Chilonzor 08:00 to 21:00 and
Yunusobod 09:00 to 22:00), attendance and sales on, the people the attendance and tasks tests use,
and a clock frozen on Wednesday 21 October 2026, 10:30 in Tashkent."""

from datetime import date, datetime, time
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from django.core.cache import cache

from apps.attendance.models import AttendanceRecord, WorkShift
from apps.companies.models import Branch
from apps.members.models import AccessRole, Position
from apps.members.permissions import Perm
from apps.sales.models import Sale
from apps.tasks.models import Task, TaskReading
from apps.tasks.tests.factories import TaskFactory

TZ = ZoneInfo("Asia/Tashkent")
DAY = date(2026, 10, 21)  # a Wednesday
NOW = datetime(2026, 10, 21, 10, 30, tzinfo=TZ)


def local(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=TZ)


@pytest.fixture(autouse=True)
def fresh_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def freeze(monkeypatch):
    """`freeze(moment)`: `timezone.now()` returns `moment` from then on."""

    def set_now(moment: datetime) -> datetime:
        monkeypatch.setattr("django.utils.timezone.now", lambda: moment)
        return moment

    set_now(NOW)
    return set_now


@pytest.fixture
def shop(company):
    company.name = "Shifo"
    company.features = ["attendance", "sales"]
    company.save(update_fields=["name", "features"])
    first = company.branches.order_by("order", "pk").first()
    first.name, first.code = "Chilonzor", "CHL"
    first.latitude, first.longitude = Decimal("41.285680"), Decimal("69.203430")
    first.opens_at, first.closes_at = time(8, 0), time(21, 0)
    first.address = "Bunyodkor 1"
    first.save()
    Branch.objects.create(
        company=company,
        name="Yunusobod",
        code="YNS",
        opens_at=time(9, 0),
        closes_at=time(22, 0),
        order=1,
    )
    return company


@pytest.fixture
def chilonzor(shop):
    return shop.branches.get(name="Chilonzor")


@pytest.fixture
def yunusobod(shop):
    return shop.branches.get(name="Yunusobod")


@pytest.fixture
def staff(shop, member, chilonzor, yunusobod):
    """owner, manager (every branch), lead (Chilonzor only: attendance and tasks),
    accountant (attendance and sales, no tasks), ali and vali (Chilonzor), sara (Yunusobod)."""
    pharmacist = Position.objects.create(company=shop, name="Farmatsevt")
    office = Position.objects.create(company=shop, name="Ofis")
    AccessRole.objects.create(
        company=shop,
        name="Branch lead",
        permissions=[Perm.DASHBOARD_ACCESS, Perm.ATTENDANCE_VIEW, Perm.TASKS_VIEW_ALL],
    )

    def make(role="Employee", branch=chilonzor, position=pharmacist, **kwargs):
        made = member.registered(shop, role, position=position, home_branch=branch, **kwargs)
        made.branches.add(branch)
        return made

    people = SimpleNamespace(
        owner=make("Owner", position=office, first_name="Dilnoza", last_name="Karimova"),
        manager=make("Manager", position=office, first_name="Mona", last_name="Aliyeva"),
        lead=make("Branch lead", position=office, first_name="Lola", last_name="Rahimova"),
        accountant=make("Accountant", position=office, first_name="Aziza", last_name="Usmonova"),
        ali=make(first_name="Ali", last_name="Valiyev"),
        vali=make(first_name="Vali", last_name="Aliyev"),
        sara=make(branch=yunusobod, first_name="Sara", last_name="Qodirova"),
        pharmacist=pharmacist,
    )
    people.manager.branches.add(yunusobod)
    people.owner.branches.add(yunusobod)
    return people


class Day:
    """Makes the rows of a day: shifts, check-ins, absences, tasks, readings, receipts."""

    def __init__(self, company):
        self.company = company

    def shift(self, person, branch, start: datetime, end: datetime, **kwargs) -> WorkShift:
        kwargs.setdefault("published_at", start)
        return WorkShift.objects.create(
            company=self.company,
            membership=person,
            branch=branch,
            date=start.astimezone(TZ).date(),
            starts_at=start,
            ends_at=end,
            **kwargs,
        )

    def stay(self, person, branch, check_in: datetime, check_out=None, **kwargs):
        kwargs.setdefault(
            "status",
            AttendanceRecord.Status.CLOSED if check_out else AttendanceRecord.Status.OPEN,
        )
        kwargs.setdefault("in_source", AttendanceRecord.Source.FACE)
        return AttendanceRecord.objects.create(
            company=self.company,
            membership=person,
            branch=branch,
            date=kwargs.pop("date", check_in.astimezone(TZ).date()),
            check_in_at=check_in,
            check_out_at=check_out,
            **kwargs,
        )

    def away(self, person, branch, day: date, status=AttendanceRecord.Status.ABSENT):
        return AttendanceRecord.objects.create(
            company=self.company, membership=person, branch=branch, date=day, status=status
        )

    def task(self, person, branch, due: datetime | None, *, by, done=None, **kwargs) -> Task:
        if done is not None:
            kwargs.setdefault("status", Task.Status.DONE)
            kwargs.setdefault("completed_at", done)
        return TaskFactory(
            assignee=person,
            created_by=by,
            kind=kwargs.pop("kind", Task.Kind.ASSIGNED),
            branch=branch,
            due_at=due,
            **kwargs,
        )

    def reading(self, task, branch, at: datetime, value: str, *, by, label="Muzlatgich 1"):
        low, high = Decimal("2"), Decimal("8")
        amount = Decimal(value)
        return TaskReading.objects.create(
            company=self.company,
            task=task,
            branch=branch,
            key="t",
            label=label,
            unit="°C",
            value=amount,
            min=low,
            max=high,
            in_range=low <= amount <= high,
            recorded_by=by,
            recorded_at=at,
        )

    def sale(self, branch, at: datetime, total: str, **kwargs) -> Sale:
        return Sale.objects.create(
            company=self.company,
            branch=branch,
            sold_at=at,
            business_day=at.astimezone(TZ).date(),
            total=Decimal(total),
            **kwargs,
        )


@pytest.fixture
def make(shop):
    return Day(shop)


@pytest.fixture
def get_live(owner_api, shop):
    """`get_live(member, **params)`: the response of `GET live/` for `member`."""

    def call(member, **params):
        return owner_api(member).get(f"/api/v1/owner/companies/{shop.pk}/live/", params)

    return call
