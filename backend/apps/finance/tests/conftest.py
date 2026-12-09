from datetime import date
from decimal import Decimal

import pytest

from apps.finance import defaults, sources
from apps.finance.models import FinanceSettings, MoneyAccount
from apps.finance.tests.factories import ExchangeRateFactory, MoneyAccountFactory

DAY = date(2026, 10, 1)
USD_RATE = Decimal("12800")


@pytest.fixture
def day():
    return DAY


@pytest.fixture
def books(company):
    """The company with its default categories and accounts, as `company_created` leaves it."""
    defaults.ensure(company)
    return company


@pytest.fixture
def turnover(books):
    """The company saved on the turnover tax, as companies made before VAT became the default
    for medicine sellers (`conf.new_settings`) still are."""
    FinanceSettings.objects.filter(company=books).update(
        tax_regime=FinanceSettings.TaxRegime.TURNOVER, vat_percent=Decimal("0")
    )
    return books


@pytest.fixture
def owner(books, member):
    return member(books, "Owner", first_name="Olim")


@pytest.fixture
def accountant(books, member):
    return member(books, "Accountant", first_name="Aziza")


@pytest.fixture
def cash(books):
    return MoneyAccount.objects.get(company=books, kind=MoneyAccount.Kind.CASH)


@pytest.fixture
def bank(books):
    return MoneyAccountFactory(company=books, name="Bank", kind=MoneyAccount.Kind.BANK)


@pytest.fixture
def dollars(books):
    return MoneyAccountFactory(company=books, name="Dollar safe", kind="safe", currency="USD")


@pytest.fixture
def usd(db):
    """The Central Bank's dollar rate on DAY: 12 800 so'm."""
    return ExchangeRateFactory(date=DAY, rate=USD_RATE)


@pytest.fixture
def src():
    """A throwaway source type, `finance.test`, as another module would register its own."""
    sources.register("finance.test", label="Test", url_template="/c/{company_id}/test/{id}")
    yield lambda id, key="": sources.Source("finance.test", id, key)
    sources.unregister("finance.test")


@pytest.fixture
def fin(books):
    """The company with its finance module switched on (the owner endpoints need it)."""
    books.features = ["finance"]
    books.save(update_fields=["features"])
    return books


@pytest.fixture
def role(db):
    """`role(company, "Name", [perms])`: a custom role, for permission and scope tests."""
    from apps.members.models import AccessRole
    from apps.members.permissions import Perm

    def make(company, name, perms):
        return AccessRole.objects.create(
            company=company, name=name, permissions=[Perm.DASHBOARD_ACCESS, *perms]
        )

    return make


@pytest.fixture
def person(db):
    """`person(company, role, branches=())`: an approved member with that role and branches."""
    from apps.members.models import Membership
    from apps.members.tests.factories import MembershipFactory

    def make(company, role, branches=(), **kwargs):
        member = MembershipFactory(
            company=company,
            role=role,
            status=Membership.Status.APPROVED,
            home_branch=branches[0] if branches else None,
            **kwargs,
        )
        if branches:
            member.branches.set(branches)
        return member

    return make


@pytest.fixture
def payroll_pays(monkeypatch):
    """`payroll_pays(day, amount)`: payroll expects to pay `amount` on `day` and on the same day
    of each month after it, as its provider hands the cash plan (`planning.register_pay_days`),
    only while the company has payroll on. `amount` may be a function of the `branch_ids` asked
    for; every call's `branch_ids` lands in the returned list."""
    from apps.finance import owner_draw, planning

    plan = {}
    calls = []

    def provider(company, today, until, *, branch_ids):
        calls.append(branch_ids)
        if not company.has_feature("payroll") or "day" not in plan:
            return []
        amount = plan["amount"](branch_ids) if callable(plan["amount"]) else plan["amount"]
        found, step = [], 0
        while (day := owner_draw._add_months(plan["day"], step)) <= until:
            if day >= today:
                found.append((day, Decimal(amount), "UZS"))
            step += 1
        return found

    monkeypatch.setattr(planning, "_pay_days", [provider])

    def pays(day, amount):
        plan.update(day=day, amount=amount)
        return calls

    return pays
