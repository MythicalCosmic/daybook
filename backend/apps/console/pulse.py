"""Live badges without table scans: version counters in the Django cache.

After a change a module calls `bump(company_id, "sales.shifts")` (after commit; the owner base
views' `bump()` does that for you). Clients poll `pulse/` every 15 s, compare the versions and
refetch only what changed. Counters (badge numbers) come from the `register_pulse` providers
and are cached per member for `COUNTERS_TTL` seconds under the company's counters generation,
which every bump moves on: a change shows in the badges on the next poll, and a poll with
nothing new reads no badge at all (only time-bound badges, "late now", "not in", wait for the
TTL).

Everything goes through the Django cache, so it works on the in-memory test cache, and keys
carry the cache's `KEY_PREFIX` (per test run and per package).
"""

import logging

from django.core.cache import cache

from apps.console import registry
from apps.members.models import Membership

logger = logging.getLogger(__name__)

# Longer than the 15 s poll, so an idle dashboard reads its badges from the cache; a write
# shows at once anyway (the generation below). Time-bound badges move within it.
COUNTERS_TTL = 60


def version_key(company_id: int, key: str) -> str:
    return f"pulse:{company_id}:{key}"


def generation_key(company_id: int) -> str:
    """The company's counters generation: moves on with every bump (no pulse key has a "#")."""
    return f"pulse:{company_id}:#counters"


def _incr(name: str) -> None:
    try:
        cache.incr(name)
    except ValueError:
        # First change since the cache started: create it (unless another bump just did).
        if not cache.add(name, 1, timeout=None):
            cache.incr(name)


def bump(company_id: int, *keys: str) -> None:
    """Move each key's version on, so every open dashboard of the company refetches it, and
    the counters generation, so every member's badges are counted again on their next poll."""
    for key in keys:
        if key not in registry.PULSE:
            logger.warning("pulse.bump(%s, %r): not a registered pulse key", company_id, key)
        _incr(version_key(company_id, key))
    if keys:
        _incr(generation_key(company_id))


def versions(company_id: int, keys: list[str]) -> dict[str, str]:
    """{key: version} as strings; a key never bumped is "0"."""
    found = cache.get_many([version_key(company_id, key) for key in keys])
    return {key: str(found.get(version_key(company_id, key), 0)) for key in keys}


def counters(member: Membership) -> dict[str, int]:
    """The member's badge numbers, cached for `COUNTERS_TTL` seconds or until the next bump.
    The generation is read before counting, so a bump during the count only retires it."""
    generation = cache.get(generation_key(member.company_id), 0)
    name = f"pulse:{member.company_id}:member:{member.pk}:{generation}"
    found = cache.get(name)
    if found is None:
        found = registry.pulse_counts(member)
        cache.set(name, found, COUNTERS_TTL)
    return found


def snapshot(member: Membership) -> dict:
    """What `GET pulse/` answers: counters and versions for the keys `member` may see."""
    keys = [counter.key for counter in registry.PULSE.visible_to(member)]
    return {"counters": counters(member), "versions": versions(member.company_id, keys)}
