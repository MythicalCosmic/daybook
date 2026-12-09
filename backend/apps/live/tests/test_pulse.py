"""The pulse keys an open live board refetches on (`services.PULSE_KEYS`): every one is
registered, and the writes the board draws move them (a Face ID scan, a finished task)."""

import pytest

from apps.attendance import services as attendance
from apps.console import pulse, registry
from apps.live import services
from apps.live.tests.conftest import DAY, local
from apps.tasks.models import Task

pytestmark = pytest.mark.django_db


def version(company, key: str) -> int:
    return int(pulse.versions(company.pk, [key])[key])


def test_every_key_the_board_refetches_on_is_registered():
    assert [key for key in services.PULSE_KEYS if key not in registry.PULSE] == []


def test_a_face_id_scan_moves_the_attendance_board(
    shop, staff, make, chilonzor, freeze, django_capture_on_commit_callbacks
):
    make.shift(staff.ali, chilonzor, local(DAY, 8), local(DAY, 20))
    before = version(shop, "attendance.board")
    with django_capture_on_commit_callbacks(execute=True):
        result = attendance.scan(
            staff.ali, at=local(DAY, 7, 56), wants="in", branch=chilonzor, quiet=True,
            notify_person=False,
        )  # fmt: skip
    assert result.record is not None
    assert version(shop, "attendance.board") > before
    stays = services.build_day(shop, DAY, membership=staff.owner)["attendance"]["stays"]
    assert [(stay["person"], stay["source"]) for stay in stays] == [(staff.ali.pk, "face")]


def test_a_finished_task_moves_the_tasks_key(shop, staff, make, chilonzor, freeze):
    task = make.task(staff.ali, chilonzor, local(DAY, 12), by=staff.manager)
    before = version(shop, "tasks.tasks")
    task.status, task.completed_at = Task.Status.DONE, local(DAY, 10, 20)
    task.save(update_fields=["status", "completed_at", "updated_at"])
    assert version(shop, "tasks.tasks") > before
