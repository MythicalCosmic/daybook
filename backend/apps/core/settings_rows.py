"""Lazy per-company settings rows (FinanceSettings, SalesSettings…), created on first read.

Each module's `conf.get_settings(company)` calls `get_or_create_for(SettingsModel, company)`.
The model has a unique link to the company (a `OneToOneField` or a unique `company` FK) and a
default for every other field, so a row can always be made from the company alone.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from django.db import IntegrityError, models, transaction

# Inside `remembered()`: {(model, company id): row}.
_REMEMBERED: ContextVar[dict | None] = ContextVar("settings_rows", default=None)


@contextmanager
def remembered() -> Iterator[None]:
    """Inside the block each company's row of each settings model is read once. For read-only
    pages that ask for the same settings many times (the money page, the cockpit); everywhere
    else every call reads the database, so a change made in the same request is always seen."""
    token = _REMEMBERED.set({})
    try:
        yield
    finally:
        _REMEMBERED.reset(token)


def get_or_create_for[M: models.Model](model: type[M], company, defaults=None) -> M:
    """The company's row of `model`, created with the field defaults when it doesn't exist
    (`defaults`: values a new row starts with instead, for this company; a callable taking
    nothing is called only when the row is made). An existing row is never changed.

    Safe under concurrency: when two requests create the row at once, the loser of the unique
    constraint reads the winner's row instead of failing.
    """
    memo = _REMEMBERED.get()
    if memo is None:
        return _read_or_create(model, company, defaults)
    key = (model, getattr(company, "pk", company))
    if key not in memo:
        memo[key] = _read_or_create(model, company, defaults)
    return memo[key]


def _read_or_create[M: models.Model](model: type[M], company, defaults=None) -> M:
    row = model._default_manager.filter(company=company).first()
    if row is not None:
        return row
    values = (defaults() if callable(defaults) else defaults) or {}
    try:
        with transaction.atomic():
            return model._default_manager.create(company=company, **values)
    except IntegrityError:
        return model._default_manager.get(company=company)
