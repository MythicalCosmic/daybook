"""The boxes' live state, in the Django cache (Redis) and never in the database (docs/KOZ.md
§5.5, §5.6, §6.3, §8):

    put_reports(agent_id, agent, cameras)  the latest live report: 30 s
    reports(camera_ids)                    {camera_id: report} of those still fresh
    agent_report(agent_id)                 the box's own numbers (version, fps, cpu) or None
    put_frame(camera_id, frame)            the latest frame of a watched camera: 10 s
    frame(camera_id)                       {at, w, h, people, jpeg} or None
    put_meta(camera_id, meta) / meta(id)   the latest boxes (of a frame or of a video): 10 s
    watch(camera_id) / watched(ids)        someone watches the camera live: 15 s
    watch_video(id, q) / video_asks(ids)   someone watches it as video in a quality (§13): 6 s
    video_watched(ids)                     the cameras watched as video in any quality
    view_branches(…) / branch_viewed(…)   someone has the live page open (§5.5 `fast`): 15 s
    mark_slow(agent_id) / slow(agent_id)   the box said a video is `slow` (§13.2): 60 s
    put_granted(agent_id, …) / granted(…)  what the budget last granted the box (§13.2)
    seen_due(agent_id)                     True at most once a minute: time to write last_seen_at
    first_view(member_id, camera_id)       True once per person and camera per 10 minutes
"""

import time

from django.core.cache import cache

LIVE_TTL = 30
FRAME_TTL = 10
WATCH_TTL = 15
VIDEO_TTL = 6  # the live view asks every 2 s (500 ms for a 0.3 box) while it shows it
VIEWED_TTL = 15  # the live page polls live/ every 5 s
SLOW_TTL = 60
QUALITIES = ("hd", "sd")
SEEN_EVERY = 60
VIEW_AUDIT_EVERY = 10 * 60


def _key(*parts) -> str:
    return "vision:" + ":".join(str(part) for part in parts)


def put_reports(agent_id: int, agent: dict, cameras: dict[int, dict]) -> None:
    values = {_key("live", camera_id): report for camera_id, report in cameras.items()}
    values[_key("agent", agent_id)] = agent
    cache.set_many(values, LIVE_TTL)


def reports(camera_ids) -> dict[int, dict]:
    ids = list(camera_ids)
    if not ids:
        return {}
    found = cache.get_many([_key("live", camera_id) for camera_id in ids])
    return {
        camera_id: found[_key("live", camera_id)]
        for camera_id in ids
        if _key("live", camera_id) in found
    }


def agent_report(agent_id: int) -> dict | None:
    return cache.get(_key("agent", agent_id))


def put_frame(camera_id: int, frame: dict) -> None:
    cache.set(_key("frame", camera_id), frame, FRAME_TTL)


def frame(camera_id: int) -> dict | None:
    return cache.get(_key("frame", camera_id))


def put_meta(camera_id: int, meta: dict) -> None:
    cache.set(_key("meta", camera_id), meta, FRAME_TTL)


def meta(camera_id: int) -> dict | None:
    return cache.get(_key("meta", camera_id))


def _video_key(camera_id: int, quality: str) -> str:
    # `hd` keeps 0.10.0's key, so a deploy in the middle of a view loses nothing.
    return _key("video", camera_id) if quality == "hd" else _key("video", camera_id, quality)


def watch_video(camera_id: int, quality: str = "hd", *, at: float | None = None) -> None:
    """Someone watches the camera as video in that quality; the value is when they last asked
    (`at`, default now), so the budget can grant the most recent asks first (§13.2)."""
    cache.set(_video_key(camera_id, quality), time.time() if at is None else at, VIDEO_TTL)


def video_asks(camera_ids) -> dict[tuple[int, str], float]:
    """{(camera_id, quality): when it was last asked} of the asks still fresh."""
    ids = list(camera_ids)
    if not ids:
        return {}
    keys = {_video_key(camera_id, q): (camera_id, q) for camera_id in ids for q in QUALITIES}
    found = cache.get_many(list(keys))
    asks = {}
    for key, value in found.items():
        # 0.10.0 stored 1 rather than a time: an old ask counts as the oldest
        asks[keys[key]] = float(value) if isinstance(value, (int, float)) and value > 1 else 0.0
    return asks


def video_watched(camera_ids) -> set[int]:
    return {camera_id for camera_id, _q in video_asks(camera_ids)}


def view_branches(branch_ids, company_id: int | None = None) -> None:
    """The live page of these branches (or, with `company_id`, of all of them) is open."""
    values = {_key("viewed", "branch", branch_id): 1 for branch_id in branch_ids or ()}
    if company_id is not None:
        values[_key("viewed", "company", company_id)] = 1
    if values:
        cache.set_many(values, VIEWED_TTL)


def branch_viewed(branch_id: int, company_id: int) -> bool:
    found = cache.get_many(
        [_key("viewed", "branch", branch_id), _key("viewed", "company", company_id)]
    )
    return bool(found)


def mark_slow(agent_id: int) -> None:
    cache.set(_key("slow", agent_id), 1, SLOW_TTL)


def slow(agent_id: int) -> bool:
    return cache.get(_key("slow", agent_id)) is not None


def put_granted(agent_id: int, granted) -> None:
    """What the last allocation granted the box (§13.2: a slow box keeps only those)."""
    cache.set(_key("granted", agent_id), sorted(list(item) for item in granted), LIVE_TTL)


def granted(agent_id: int) -> set[tuple[int, str]]:
    return {(int(c), str(q)) for c, q in cache.get(_key("granted", agent_id)) or []}


def watch(camera_id: int) -> None:
    cache.set(_key("watch", camera_id), 1, WATCH_TTL)


def watched(camera_ids) -> set[int]:
    ids = list(camera_ids)
    if not ids:
        return set()
    found = cache.get_many([_key("watch", camera_id) for camera_id in ids])
    return {camera_id for camera_id in ids if _key("watch", camera_id) in found}


def seen_due(agent_id: int) -> bool:
    return cache.add(_key("seen", agent_id), 1, SEEN_EVERY)


def first_view(member_id: int, camera_id: int) -> bool:
    return cache.add(_key("viewed", member_id, camera_id), 1, VIEW_AUDIT_EVERY)


def forget_seen(agent_id: int) -> None:
    """The next report writes last_seen_at at once (after pairing again, say)."""
    cache.delete(_key("seen", agent_id))
