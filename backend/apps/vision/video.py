"""Live video through Daybook (docs/KOZ.md §13): the box publishes a watched camera over SRT to
the video relay (MediaMTX) next to Daybook, the browser plays it over WebRTC (WHEP), and the relay
asks `allowed()` about every connection.

    enabled()                         the relay is configured (§13.1)
    offered(camera) / why_not(camera) video can be asked of this camera's box now, or why not
    allocate(agent)                   what the box's upload budget grants of the asks (§13.2)
    publish_url(camera, q)            the box's SRT address with a publish token (§13.3)
    read_info(camera, member, q)      {"whep", "token", "q", "boxes_drawn"} for the browser (§13.4)
    allowed(body)                     the relay's auth call (§13.5)

Two qualities (§13): `hd` on the path `koz/<id>` (as in 0.10.0) and `sd` on `koz/<id>/sd`. Tokens
are Django-signed with `.` between their parts, so they sit in an SRT stream id (which splits on
`:`) as they are.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlencode

from django.conf import settings
from django.core import signing
from django.utils.crypto import constant_time_compare

from apps.vision import conf, live
from apps.vision.models import Agent, Camera

PUBLISH_MAX_AGE = 10 * 60
READ_MAX_AGE = 60
SRT_LATENCY_US = 400_000
QUALITIES = live.QUALITIES
COST_KBPS = {"hd": 1000, "sd": 300}
PATH = re.compile(r"^koz/(\d{1,10})(/sd)?$")
_PUBLISH = signing.TimestampSigner(salt="vision.video.publish", sep=".")
_READ = signing.TimestampSigner(salt="vision.video.read", sep=".")


def enabled() -> bool:
    passphrase = settings.KOZ_VIDEO_PASSPHRASE
    return bool(
        settings.KOZ_VIDEO_SRT and settings.KOZ_VIDEO_AUTH_SECRET and 10 <= len(passphrase) <= 79
    )


def quality(value) -> str:
    """`hd` unless `sd` is asked for."""
    return "sd" if str(value or "").lower() == "sd" else "hd"


def path_of(camera_id: int, q: str = "hd") -> str:
    return f"koz/{camera_id}" if quality(q) == "hd" else f"koz/{camera_id}/sd"


def box_version(agent: Agent) -> int:
    """What the box's last live report said it can publish: 0 nothing, 1 one quality with
    nothing drawn in (box 0.3), 2 both qualities with the boxes drawn in (box 0.4)."""
    report = live.agent_report(agent.pk) or {}
    if not report.get("video"):
        return 0
    return max(1, int(report.get("video_v") or 1))


def why_not(camera: Camera) -> str | None:
    """None when video can be asked of this camera now (the relay is there, the box is a real,
    paired one that reported `video` in its last live report, §5.5: fresh for 30 s); else
    `offline` (no report) or `no_video`."""
    agent = camera.agent
    if not enabled() or agent.demo or agent.removed_at is not None or not agent.paired:
        return "no_video"
    report = live.agent_report(agent.pk)
    if report is None:
        return "offline"
    return None if report.get("video") else "no_video"


def offered(camera: Camera) -> bool:
    return why_not(camera) is None


@dataclass
class Allocation:
    """What the box may publish now (`granted`) and what it may not (`denied`, with why)."""

    granted: set[tuple[int, str]] = field(default_factory=set)
    denied: dict[tuple[int, str], str] = field(default_factory=dict)


def allocate(agent: Agent, camera_ids=None) -> Allocation:
    """§13.2: the box's `video_kbps` shared among the fresh asks of its cameras, `hd` first (the
    most recent `hd` always), then `sd` from the most recently asked. A box that reported a
    quality `slow` in the last 60 s keeps the `sd` it had and gets no new one; a 0.3 box only
    gets `hd`."""
    if camera_ids is None:
        camera_ids = list(agent.cameras.values_list("pk", flat=True))
    asks = live.video_asks(camera_ids)
    result = Allocation()
    if not asks:
        return result
    kind = box_version(agent) if enabled() and not agent.demo else 0
    if kind == 0:
        reason = "offline" if enabled() and live.agent_report(agent.pk) is None else "no_video"
        result.denied = dict.fromkeys(asks, reason)
        return result
    budget = conf.get_settings(agent.company).video_kbps
    hd = sorted((ask for ask in asks if ask[1] == "hd"), key=lambda ask: -asks[ask])
    sd = sorted((ask for ask in asks if ask[1] == "sd"), key=lambda ask: -asks[ask])
    for index, ask in enumerate(hd):
        if index == 0 or budget >= COST_KBPS["hd"]:
            result.granted.add(ask)
            budget -= COST_KBPS["hd"]
        else:
            result.denied[ask] = "budget"
    had = live.granted(agent.pk) if live.slow(agent.pk) else None
    for ask in sd:
        if kind < 2:
            result.denied[ask] = "no_video"
        elif had is not None and ask not in had:
            result.denied[ask] = "budget"
        elif budget >= COST_KBPS["sd"]:
            result.granted.add(ask)
            budget -= COST_KBPS["sd"]
        else:
            result.denied[ask] = "budget"
    return result


def publish_url(camera: Camera, q: str = "hd") -> str:
    q = quality(q)
    token = _PUBLISH.sign_object({"c": camera.pk, "a": camera.agent_id, "q": q}, compress=False)
    query = urlencode(
        {
            "streamid": f"publish:{path_of(camera.pk, q)}:box:{token}",
            "passphrase": settings.KOZ_VIDEO_PASSPHRASE,
            "pbkeylen": 32,
            "latency": SRT_LATENCY_US,
        },
        safe=":/",
    )
    return f"{settings.KOZ_VIDEO_SRT.rstrip('/')}?{query}"


def read_info(camera: Camera, member_id: int, q: str = "hd") -> dict:
    q = quality(q)
    token = _READ.sign_object({"c": camera.pk, "m": member_id, "q": q}, compress=False)
    base = settings.KOZ_VIDEO_WHEP.rstrip("/")
    return {
        "whep": f"{base}/{path_of(camera.pk, q)}/whep",
        "token": token,
        "q": q,
        "boxes_drawn": box_version(camera.agent) >= 2,
    }


def secret_ok(secret: str) -> bool:
    expected = settings.KOZ_VIDEO_AUTH_SECRET
    return bool(expected) and constant_time_compare(secret or "", expected)


def _unsign(signer: signing.TimestampSigner, token: str, max_age: int) -> dict | None:
    try:
        value = signer.unsign_object(token or "", max_age=max_age)
    except signing.BadSignature, ValueError, TypeError:
        return None
    return value if isinstance(value, dict) else None


def _claim_fits(claim: dict | None, camera_id: int, q: str) -> bool:
    # A token from 0.10.0 has no quality: it was for `hd`.
    return bool(claim) and claim.get("c") == camera_id and claim.get("q", "hd") == q


def allowed(body: dict) -> bool:
    """§13.5: a box publishing its camera over SRT, or a viewer reading it over WebRTC, each for
    the path and quality its token names."""
    if not enabled() or not isinstance(body, dict):
        return False
    match = PATH.match(str(body.get("path") or ""))
    if match is None:
        return False
    camera_id = int(match.group(1))
    q = "sd" if match.group(2) else "hd"
    action, protocol = body.get("action"), body.get("protocol")
    if action == "publish" and protocol == "srt":
        claim = _unsign(_PUBLISH, str(body.get("password") or ""), PUBLISH_MAX_AGE)
        if not _claim_fits(claim, camera_id, q):
            return False
        return (
            Camera.objects.filter(
                pk=camera_id,
                agent_id=claim.get("a"),
                agent__removed_at__isnull=True,
                agent__demo=False,
                company__is_active=True,
            )
            .exclude(agent__token_hash="")
            .exists()
        )
    if action == "read" and protocol == "webrtc":
        claim = _unsign(_READ, str(body.get("token") or ""), READ_MAX_AGE)
        if not _claim_fits(claim, camera_id, q):
            return False
        return Camera.objects.filter(pk=camera_id, company__is_active=True).exists()
    return False
