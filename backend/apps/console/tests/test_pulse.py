"""Live badges: version counters in the Django cache and per-member counters."""

import pytest
from django.core.cache import cache
from django.utils import timezone

from apps.console import pulse, registry
from apps.members.permissions import Perm

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("isolated_registries")]


@pytest.fixture(autouse=True)
def empty_cache():
    cache.clear()


def pulse_url(company) -> str:
    return f"/api/v1/owner/companies/{company.pk}/pulse/"


def test_bump_moves_the_version_on(company):
    registry.register_pulse("console.things", perm=None, count=None)

    assert pulse.versions(company.pk, ["console.things"]) == {"console.things": "0"}
    pulse.bump(company.pk, "console.things")
    pulse.bump(company.pk, "console.things")
    assert pulse.versions(company.pk, ["console.things"]) == {"console.things": "2"}


def test_versions_are_per_company(company, other_company):
    registry.register_pulse("console.things", perm=None, count=None)

    pulse.bump(company.pk, "console.things")

    assert pulse.versions(other_company.pk, ["console.things"]) == {"console.things": "0"}


def test_bumping_an_unregistered_key_warns(company, caplog):
    pulse.bump(company.pk, "console.typo")

    assert "not a registered pulse key" in caplog.text


def test_cache_keys_carry_the_run_prefix(settings):
    assert settings.CACHES["default"]["KEY_PREFIX"].startswith("t:")
    assert pulse.version_key(3, "sales.shifts") == "pulse:3:sales.shifts"


def test_pulse_endpoint_filters_counters_and_versions_by_permission(company, member, owner_api):
    registry.register_pulse("console.reviews", perm=Perm.TASKS_CONFIRM, count=lambda m: 4)
    registry.register_pulse("console.payroll", perm=Perm.PAYROLL_VIEW, count=lambda m: 9)
    registry.register_pulse("console.payroll_runs", perm=Perm.PAYROLL_VIEW, count=None)
    pulse.bump(company.pk, "console.payroll_runs")
    manager = member(company, "Manager")

    response = owner_api(manager).get(pulse_url(company))

    assert response.status_code == 200
    assert response.data["counters"]["console.reviews"] == 4
    assert "console.payroll" not in response.data["counters"]
    assert "console.payroll_runs" not in response.data["versions"]
    assert response.data["versions"]["console.reviews"] == "0"


def test_counters_are_cached_per_member_until_the_next_bump(
    company, other_company, member, owner_api
):
    calls = []
    registry.register_pulse(
        "console.slow", perm=None, count=lambda m: calls.append(m.pk) or len(calls)
    )
    registry.register_pulse("console.things", perm=None, count=None)
    owner, manager = member(company, "Owner"), member(company, "Manager")

    def slow(who) -> int:
        return owner_api(who).get(pulse_url(company)).data["counters"]["console.slow"]

    assert (slow(owner), slow(owner), slow(manager)) == (1, 1, 2)
    pulse.bump(other_company.pk, "console.things")  # another company's change
    assert slow(owner) == 1
    pulse.bump(company.pk, "console.things")  # any change in the company counts again
    assert (slow(owner), slow(owner), slow(manager)) == (3, 3, 4)
    # Longer than the 15 s poll: an idle dashboard reads its badges from the cache.
    assert pulse.COUNTERS_TTL >= 30


def test_a_write_shows_in_the_next_poll(
    company, member, owner_api, sent_messages, django_capture_on_commit_callbacks
):
    from datetime import timedelta

    from apps.timeoff import services as timeoff

    owner = member.registered(company, "Owner")
    worker = member.registered(company, first_name="Ali")
    client = owner_api(owner)
    before = client.get(pulse_url(company)).data
    assert before["counters"]["timeoff.pending"] == 0

    with django_capture_on_commit_callbacks(execute=True):
        timeoff.request_time_off(
            worker,
            first_day=timezone.localdate() + timedelta(days=3),
            last_day=timezone.localdate() + timedelta(days=4),
        )

    after = client.get(pulse_url(company)).data
    assert after["counters"]["timeoff.pending"] == 1
    assert after["versions"]["timeoff.pending"] != before["versions"]["timeoff.pending"]


def test_an_idle_poll_reads_only_who_asks(company, member, owner_api):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    client = owner_api(member(company, "Owner"))
    assert client.get(pulse_url(company)).status_code == 200

    with CaptureQueriesContext(connection) as ctx:
        again = client.get(pulse_url(company))

    assert again.status_code == 200
    assert len(ctx.captured_queries) <= 3, [q["sql"][:80] for q in ctx.captured_queries]


def test_the_needs_you_badge_counts_every_queue(company, member, owner_api):
    registry.register_queue(
        "console.a", perm=None, label="A", count=lambda m: 2, items=lambda m, limit: []
    )
    registry.register_queue(
        "console.b", perm=Perm.PAYROLL_VIEW, label="B", count=lambda m: 5, items=lambda m, limit: []
    )

    owner_counts = owner_api(member(company, "Owner")).get(pulse_url(company)).data["counters"]
    manager_counts = owner_api(member(company, "Manager")).get(pulse_url(company)).data["counters"]

    assert owner_counts["console.queue"] == 7
    assert manager_counts["console.queue"] == 2


def test_pulse_needs_dashboard_access_in_that_company(company, other_company, member, owner_api):
    employee = member(company)
    owner = member(other_company, "Owner")

    assert owner_api(employee).get(pulse_url(company)).status_code == 403
    assert owner_api(owner).get(pulse_url(company)).status_code == 404


def test_a_count_two_badges_share_runs_once_per_poll(company, member, owner_api):
    calls = []

    def pending(m):
        calls.append(m.pk)
        return 3

    registry.register_queue(
        "console.requests", perm=None, label="R", count=pending, items=lambda m, limit: []
    )
    registry.register_pulse("console.requests", perm=None, count=pending)
    owner = member(company, "Owner")

    counters = owner_api(owner).get(pulse_url(company)).data["counters"]

    assert counters["console.requests"] == 3
    assert counters["console.queue"] >= 3
    assert calls == [owner.pk]
    # Outside a poll nothing is remembered: "Needs you" counts afresh every time.
    registry.queue_counts(owner)
    registry.queue_counts(owner)
    assert calls == [owner.pk] * 3


def test_a_poll_reads_as_many_rows_with_more_waiting(company, member, owner_api):
    """The real badges: the queries of an uncached poll don't grow with what waits."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from apps.members.models import Membership

    owner = member(company, "Owner")
    client = owner_api(owner)

    def poll() -> int:
        cache.clear()
        with CaptureQueriesContext(connection) as ctx:
            assert client.get(pulse_url(company)).status_code == 200
        return len(ctx.captured_queries)

    member(company, status=Membership.Status.PENDING, onboarded_at=timezone.now())
    poll()  # the first one also makes the modules' settings rows
    few = poll()
    for _ in range(5):
        member(company, status=Membership.Status.PENDING, onboarded_at=timezone.now())
    assert poll() == few
