"""Every terminal numbers its people on its own (a link per terminal, the name check) and linking a
number turns its earlier scans into attendance (the replay).

The production case: on terminal "Asosiy" number 4 is Mashxura, on terminal "Kirish" number 4 is
Zulfiya Xoliqova; Mashxura's scans were counted as Zulfiya's."""

from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.attendance import services as attendance
from apps.attendance.models import AttendanceRecord
from apps.attendance.tests.factories import shift_at
from apps.faceid import hikvision
from apps.faceid import services as face
from apps.faceid.models import FaceDevice, FaceEvent, FaceLink
from apps.faceid.tests import samples as hik
from apps.faceid.tests.conftest import DAY, local
from apps.inbox.models import Notification

pytestmark = pytest.mark.django_db

Action, Flag = FaceEvent.Action, FaceEvent.Flag


@pytest.fixture
def people(staff):
    """Bob is Zulfiya Xoliqova. Mashxura, whom the terminals call "Mashxura", isn't in Daybook by
    that name: the owner links her number to Sara (who has no number yet)."""
    staff.bob.first_name, staff.bob.last_name = "Zulfiya", "Xoliqova"
    staff.bob.save()
    staff.sara.face_links.all().delete()
    return staff


@pytest.fixture
def terminals(people, chilonzor, yunusobod, freeze):
    """ "Kirish" at Chilonzor and "Asosiy" at Yunusobod, both added ten days before DAY."""
    freeze(local(DAY - timedelta(days=10), 6, 0))
    kirish = FaceDevice.objects.create(company=chilonzor.company, branch=chilonzor, name="Kirish")
    asosiy = FaceDevice.objects.create(company=yunusobod.company, branch=yunusobod, name="Asosiy")
    return kirish, asosiy


@pytest.fixture
def post(freeze, django_capture_on_commit_callbacks):
    """`post(device, at, number=, name=)`: the terminal posts a scan made `at`, delivered then."""
    serials = iter(range(5000, 9999))

    def send(device, at, *, number, name, received=None, **fields):
        content_type, body = hik.multipart(
            hik.event(at=at.isoformat(), number=number, name=name, serial=next(serials), **fields),
            picture=hik.jpeg(),
        )
        freeze(received or at)
        with django_capture_on_commit_callbacks(execute=True):
            stored = face.receive(device, hikvision.parse(content_type, body))
        return stored[0] if stored else None

    return send


@pytest.fixture
def silence(monkeypatch):
    """Every message a scan could set off, recorded instead of sent."""
    sent = []
    for name in (
        "late_arrival",
        "outside_check_in",
        "scan_message",
        "overtime_waiting",
        "auto_closed",
    ):
        monkeypatch.setattr(
            f"apps.attendance.notify.{name}",
            lambda *args, name=name, **kwargs: sent.append(("attendance", name)),
        )
    for name in ("scan", "unlinked", "stranger"):
        monkeypatch.setattr(
            f"apps.faceid.notify.{name}",
            lambda *args, name=name, **kwargs: sent.append(("faceid", name)),
        )
    for task in ("send_telegram_message", "send_routed_message"):
        monkeypatch.setattr(
            f"apps.attendance.notify.{task}.delay",
            lambda *args, task=task, **kwargs: sent.append(("telegram", task)),
        )
    return sent


def link(company, number, member, device=None, *, by=None):
    return face.link_number(company, by=by, employee_no=number, membership=member, device=device)


def settings(company, **changes):
    return face.update_settings(company, by=None, **changes)


# A link per terminal ------------------------------------------------------------------------


def test_the_production_case_mashxura_is_not_counted_as_zulfiya(people, terminals, post):
    kirish, asosiy = terminals
    zulfiya, mashxura = people.bob, people.sara
    at = local(DAY, 8, 50)
    first = post(kirish, at, number="4", name="Zulfiya Xoliqova")
    assert first.membership == zulfiya and Flag.AUTO_LINKED in first.flags
    made = FaceLink.objects.get(number_key="4")
    assert made.auto and made.device == kirish  # linked by name on that terminal only
    # Number 4 on the other terminal is somebody else: not Zulfiya's attendance.
    other = post(asosiy, at + timedelta(minutes=5), number="4", name="Mashxura")
    assert other.membership is None and other.action == Action.NOT_LINKED
    assert list(face.unlinked_numbers(people.ali.company).values_list("device_id", "number_key"))
    assert AttendanceRecord.objects.filter(membership=zulfiya).count() == 1
    # Linked on Asosiy: each terminal's number 4 is its own person from now on.
    made = link(people.ali.company, "4", mashxura, asosiy)
    assert made.device == asosiy and made.replayed == 1
    other.refresh_from_db()
    assert other.membership == mashxura and other.action == Action.CHECKED_IN
    assert post(asosiy, local(DAY, 9, 30), number="4", name="Mashxura").membership == mashxura
    assert post(kirish, local(DAY, 9, 31), number="4", name="Zulfiya").membership == zulfiya
    assert AttendanceRecord.objects.filter(membership=mashxura).count() == 1
    assert not face.unlinked_numbers(people.ali.company).exists()


def test_a_link_for_every_terminal_holds_where_a_terminal_has_none(people, terminals, post):
    kirish, asosiy = terminals
    zulfiya, mashxura = people.bob, people.sara
    company = people.ali.company
    link(company, "4", zulfiya)  # for every terminal, like every link before links had terminals
    assert post(asosiy, local(DAY, 8, 0), number="4", name="Zulfiya").membership == zulfiya
    link(company, "4", mashxura, asosiy)
    assert FaceLink.objects.filter(number_key="4").count() == 2
    assert post(asosiy, local(DAY, 9, 0), number="4", name="").membership == mashxura
    assert post(kirish, local(DAY, 9, 1), number="4", name="").membership == zulfiya
    rows = face.unlinked_numbers(company)
    assert not rows.exists()


def test_the_name_check_sets_a_link_for_every_terminal_aside(people, terminals, post):
    _kirish, asosiy = terminals
    zulfiya = people.bob
    company = people.ali.company
    link(company, "4", zulfiya)
    event = post(asosiy, local(DAY, 8, 0), number="4", name="Mashxura")
    assert event.membership is None and event.action == Action.NOT_LINKED
    assert Flag.NAME_MISMATCH in event.flags
    # Shown as a number to link on that terminal (the badge counts it).
    assert list(face.unlinked_numbers(company).values_list("device_id", "number_key")) == [
        (asosiy.pk, "4")
    ]
    # Names that are hers: in Cyrillic, shortened, last name first; an empty name never blocks.
    for minute, name in enumerate(("Зульфия", "Zulfi", "XOLIQOVA zulfiya", "", "Xodim 4"), 10):
        scanned = post(asosiy, local(DAY, 9, minute * 4), number="4", name=name)
        assert scanned.membership == zulfiya, name
    # Switched off, the company's link holds whatever the name.
    settings(company, check_names=False)
    assert post(asosiy, local(DAY, 12, 0), number="4", name="Mashxura").membership == zulfiya


def test_a_name_that_differs_never_makes_a_new_person_take_the_number(
    people, terminals, post, monkeypatch
):
    """Davomat makes an employee of a number nobody has; a number the company linked isn't one."""
    asked = []
    monkeypatch.setattr(face, "_UNKNOWN_NUMBER_HANDLERS", [lambda *args: asked.append(args)])
    _kirish, asosiy = terminals
    link(people.ali.company, "4", people.bob)
    assert post(asosiy, local(DAY, 8, 0), number="4", name="Mashxura").membership is None
    assert asked == []
    post(asosiy, local(DAY, 8, 1), number="77", name="Gulnora")
    assert len(asked) == 1  # a number nobody has still asks


def test_the_name_check_links_the_right_person_by_name_on_that_terminal(people, terminals, post):
    kirish, asosiy = terminals
    people.sara.first_name, people.sara.last_name = "Mashxura", "Karimova"
    people.sara.save()  # now in Daybook by her name
    link(people.ali.company, "4", people.bob)  # Zulfiya, for every terminal
    event = post(asosiy, local(DAY, 8, 0), number="4", name="Mashxura Karimova")
    assert event.membership == people.sara and Flag.AUTO_LINKED in event.flags
    assert FaceLink.objects.get(number_key="4", device=asosiy).membership == people.sara
    assert post(kirish, local(DAY, 8, 5), number="4", name="").membership == people.bob


@pytest.mark.parametrize(
    ("name", "differs"),
    [
        ("Mashxura", True),
        ("Mashxura Karimova", True),
        ("Zulfiya", False),
        ("Зульфия Холиқова", False),
        ("ZULFIYA", False),
        ("Zulfiye", False),  # spelled a little differently
        ("Zulfi", False),  # shortened
        ("Xoliqova Zulfiya", False),
        ("Xoliqova", False),  # the last name alone
        ("Xoliqova Mashxura", True),  # her sister
        ("", False),
        ("   ", False),
        ("User 4", False),  # a placeholder
    ],
)
def test_names_differ(people, name, differs):
    assert face.names_differ(name, people.bob) is differs


def test_the_sample_names_of_the_tests_still_match():
    """ "Ali" on Daybook is "Alisher Valiyev" on the terminal: a first name shortened matches."""

    class Person:
        first_name, last_name = "Ali", ""

    assert not face.names_differ("Alisher Valiyev", Person())


# The owner API ------------------------------------------------------------------------------


def url(company, path):
    return f"/api/v1/owner/companies/{company.pk}/faceid/{path}"


def test_linking_on_one_terminal_or_every_terminal(people, terminals, post, owner_api):
    _kirish, asosiy = terminals
    company = people.ali.company
    post(asosiy, local(DAY, 9, 20), number="4", name="Mashxura")
    client = owner_api(people.manager)
    response = client.post(
        url(company, "links/"),
        {"employee_no": "4", "member_id": people.sara.pk, "device_id": asosiy.pk},
        format="json",
    )
    assert response.status_code == 201
    data = response.json()
    assert data["device"] == {"id": asosiy.pk, "name": "Asosiy"} and data["replayed"] == 1
    response = client.post(
        url(company, "links/"), {"employee_no": "4", "member_id": people.bob.pk}, format="json"
    )
    assert response.status_code == 201 and response.json()["device"] is None
    rows = [row for row in client.get(url(company, "links/")).json() if row["employee_no"] == "4"]
    assert [row["device"] and row["device"]["name"] for row in rows] == [None, "Asosiy"]
    people_rows = client.get(url(company, "people/")).json()
    row = next(row for row in people_rows if row["employee_no"] == "4")
    assert row["device"]["id"] == asosiy.pk and row["member"]["id"] == people.sara.pk
    assert row["link"]["device"] == {"id": asosiy.pk, "name": "Asosiy"}


def test_a_terminal_of_another_company_is_a_404(people, terminals, owner_api, other_company):
    branch = other_company.branches.first()
    theirs = FaceDevice.objects.create(company=other_company, branch=branch, name="X")
    response = owner_api(people.manager).post(
        url(people.ali.company, "links/"),
        {"employee_no": "4", "member_id": people.sara.pk, "device_id": theirs.pk},
        format="json",
    )
    assert response.status_code == 404
    assert not FaceLink.objects.filter(number_key="4").exists()


def test_the_people_list_shows_a_number_to_link_on_its_terminal(people, terminals, post, owner_api):
    kirish, asosiy = terminals
    company = people.ali.company
    link(company, "4", people.bob)
    post(kirish, local(DAY, 8, 0), number="4", name="Zulfiya")
    post(asosiy, local(DAY, 8, 1), number="4", name="Mashxura")
    rows = owner_api(people.manager).get(url(company, "people/")).json()
    mine = {row["device"]["name"]: row for row in rows if row["employee_no"] == "4"}
    assert mine["Kirish"]["member"]["id"] == people.bob.pk and mine["Kirish"]["mismatch"] is None
    assert mine["Asosiy"]["member"] is None and mine["Asosiy"]["link"] is None
    assert mine["Asosiy"]["mismatch"]["id"] == people.bob.pk


# The replay ---------------------------------------------------------------------------------


def test_linking_turns_the_numbers_scans_into_attendance(people, terminals, post, freeze, silence):
    _kirish, asosiy = terminals
    company, mashxura = people.ali.company, people.sara
    settings(company, scan_mode="both")
    shift_at(mashxura, DAY, branch=asosiy.branch)  # 09:00 to 18:00
    came = post(asosiy, local(DAY, 9, 20), number="4", name="Mashxura")
    left = post(asosiy, local(DAY, 18, 5), number="4", name="Mashxura")
    again = post(asosiy, local(DAY, 18, 6), number="4", name="Mashxura")  # a repeat
    old = post(asosiy, local(DAY - timedelta(days=8), 9, 0), number="4", name="Mashxura",
               received=local(DAY - timedelta(days=8), 9, 0))  # fmt: skip
    assert {event.action for event in (came, left, again, old)} == {Action.NOT_LINKED}
    silence.clear()  # what the live scans sent ("who came", unknown)
    freeze(local(DAY, 20, 0))
    made = link(company, "4", mashxura, asosiy)
    assert made.replayed == 2
    for event in (came, left, again, old):
        event.refresh_from_db()
    assert (came.action, left.action, again.action) == (
        Action.CHECKED_IN,
        Action.CHECKED_OUT,
        Action.REPEAT,
    )
    assert Flag.REPLAYED in came.flags and came.membership == mashxura
    (record,) = AttendanceRecord.objects.filter(membership=mashxura)
    assert record.check_in_at == local(DAY, 9, 20) and record.check_out_at == local(DAY, 18, 5)
    assert record.is_late and record.late_minutes == 20 and record.shift_id
    assert came.record_id == record.pk
    # Older than the window: shown as hers, not counted.
    assert old.action == Action.NOT_LINKED and old.membership == mashxura
    # Linking again changes nothing (nothing waits any more).
    assert link(company, "4", mashxura, asosiy).replayed == 0
    assert AttendanceRecord.objects.filter(membership=mashxura).count() == 1
    assert silence == []


def test_the_replay_window_is_a_setting(people, terminals, post, freeze):
    _kirish, asosiy = terminals
    company, mashxura = people.ali.company, people.sara
    two_days = post(asosiy, local(DAY - timedelta(days=2), 9, 0), number="4", name="Mashxura")
    settings(company, replay_days=0)
    freeze(local(DAY, 20, 0))
    assert link(company, "4", mashxura, asosiy).replayed == 0
    two_days.refresh_from_db()
    assert two_days.action == Action.NOT_LINKED and two_days.membership == mashxura
    assert not AttendanceRecord.objects.filter(membership=mashxura).exists()
    FaceLink.objects.filter(number_key="4").delete()
    FaceEvent.objects.filter(pk=two_days.pk).update(membership=None)
    settings(company, replay_days=1)
    assert link(company, "4", mashxura, asosiy).replayed == 0  # two days ago: outside 1 day
    settings(company, replay_days=3)
    FaceLink.objects.filter(number_key="4").delete()
    FaceEvent.objects.filter(pk=two_days.pk).update(membership=None)
    assert link(company, "4", mashxura, asosiy).replayed == 1


def test_the_replay_never_touches_history(people, terminals, post, freeze):
    """Nothing from before the terminal was added, nothing delivered over a day late (the
    Davomat edition's rule): such scans are never stored, and never replayed if one were."""
    _kirish, asosiy = terminals
    company, mashxura = people.ali.company, people.sara
    live = post(asosiy, local(DAY, 9, 0), number="4", name="Mashxura")
    fields = {
        "company": company,
        "device": asosiy,
        "employee_no": "4",
        "number_key": "4",
        "name_on_device": "Mashxura",
        "kind": FaceEvent.Kind.PERSON,
        "action": Action.NOT_LINKED,
    }
    before_added = FaceEvent.objects.create(
        event_at=asosiy.created_at - timedelta(minutes=30),
        received_at=asosiy.created_at,
        **fields,
    )
    days_late = FaceEvent.objects.create(
        event_at=local(DAY - timedelta(days=3), 9, 0), received_at=local(DAY, 9, 5), **fields
    )
    test_scan = FaceEvent.objects.create(
        event_at=local(DAY, 8, 0), received_at=local(DAY, 8, 0), flags=[Flag.SIMULATED], **fields
    )
    settings(company, replay_days=30, scan_mode="both")
    freeze(local(DAY, 20, 0))
    assert link(company, "4", mashxura, asosiy).replayed == 1
    for event in (live, before_added, days_late, test_scan):
        event.refresh_from_db()
    assert live.action == Action.CHECKED_IN
    assert {before_added.action, days_late.action, test_scan.action} == {Action.NOT_LINKED}
    assert AttendanceRecord.objects.filter(membership=mashxura).count() == 1


def test_the_replay_sends_nothing_even_when_it_closes_a_forgotten_check_in(
    people, terminals, post, freeze, silence, django_capture_on_commit_callbacks
):
    _kirish, asosiy = terminals
    company, mashxura = people.ali.company, people.sara
    settings(company, scan_mode="both")
    freeze(local(DAY - timedelta(days=2), 9, 0))
    attendance.check_in(mashxura, branch=asosiy.branch, now=local(DAY - timedelta(days=2), 9, 0))
    shift_at(mashxura, DAY, branch=asosiy.branch)
    post(asosiy, local(DAY, 9, 40), number="4", name="Mashxura")  # late, and not linked
    notes = Notification.objects.count()
    silence.clear()  # what the live scan sent ("who came", unknown)
    freeze(local(DAY, 20, 0))
    with django_capture_on_commit_callbacks(execute=True):
        made = link(company, "4", mashxura, asosiy)
    assert made.replayed == 1
    forgotten, today = AttendanceRecord.objects.filter(membership=mashxura).order_by("check_in_at")
    assert forgotten.check_out_at is not None and today.is_late
    assert silence == [] and Notification.objects.count() == notes


def test_a_live_scan_still_tells(people, terminals, post, silence):
    """The control for the test above: the same scan live, linked, does send."""
    _kirish, asosiy = terminals
    link(people.ali.company, "4", people.sara, asosiy)
    shift_at(people.sara, DAY, branch=asosiy.branch)
    post(asosiy, local(DAY, 9, 40), number="4", name="Mashxura")
    assert ("attendance", "late_arrival") in silence


# The command for links made before links had terminals ----------------------------------------


def test_old_automatic_links_move_to_the_terminal_whose_scan_made_them(people, terminals, post):
    kirish, asosiy = terminals
    company = people.ali.company
    post(kirish, local(DAY, 8, 0), number="4", name="Zulfiya Xoliqova")
    made = FaceLink.objects.get(number_key="4")
    FaceLink.objects.filter(pk=made.pk).update(device=None)  # as made before 0.8.5
    by_hand = link(company, "9", people.vali)  # a link made by hand stays for every terminal
    nowhere = FaceLink.objects.create(
        company=company, employee_no="5", membership=people.ali, auto=True
    )  # no scan made it

    out = StringIO()
    call_command("faceid_scope_auto_links", stdout=out)
    assert "1 automatic link(s) to move, 1 left" in out.getvalue() and "Dry run" in out.getvalue()
    made.refresh_from_db()
    assert made.device is None  # a dry run writes nothing

    out = StringIO()
    call_command("faceid_scope_auto_links", "--apply", stdout=out)
    assert "1 automatic link(s) moved, 1 left" in out.getvalue()
    made.refresh_from_db()
    by_hand.refresh_from_db()
    nowhere.refresh_from_db()
    assert made.device == kirish and by_hand.device is None and nowhere.device is None
    out = StringIO()
    call_command("faceid_scope_auto_links", "--apply", stdout=out)  # again: nothing to do
    assert "0 automatic link(s) moved, 1 left" in out.getvalue()
    # Mashxura's number 4 on Asosiy is no longer Zulfiya's.
    assert post(asosiy, local(DAY, 9, 0), number="4", name="Mashxura").membership is None


def test_the_command_leaves_a_link_whose_terminal_has_its_own(people, terminals, post):
    kirish, _asosiy = terminals
    post(kirish, local(DAY, 8, 0), number="4", name="Zulfiya Xoliqova")
    made = FaceLink.objects.get(number_key="4")
    FaceLink.objects.filter(pk=made.pk).update(device=None)
    link(people.ali.company, "4", people.sara, kirish)
    out = StringIO()
    call_command("faceid_scope_auto_links", "--apply", stdout=out)
    assert "already has a link" in out.getvalue()
    made.refresh_from_db()
    assert made.device is None


# The migration ------------------------------------------------------------------------------


def test_the_migration_keeps_existing_links_for_every_terminal(people, terminals):
    company, ali = people.ali.company, people.ali
    executor = MigrationExecutor(connection)
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    executor.migrate([("faceid", "0004_f2_bot")])
    old_apps = executor.loader.project_state([("faceid", "0004_f2_bot")]).apps
    OldLink = old_apps.get_model("faceid", "FaceLink")
    OldLink.objects.create(
        company_id=company.pk, employee_no="0007", number_key="7", membership_id=ali.pk
    )
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    executor = MigrationExecutor(connection)
    executor.migrate([("faceid", "0005_link_per_terminal")])
    kept = FaceLink.objects.get(number_key="7")
    assert kept.device is None and kept.membership_id == ali.pk
    for terminal in terminals:
        found, _mismatch = face.resolve_link(terminal, "7", "", face.conf.get_settings(company))
        assert found == kept
