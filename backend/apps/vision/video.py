"""Live video through Daybook (docs/KOZ.md §13): the box publishes a watched camera over SRT to
the video relay (MediaMTX) next to Daybook, the browser plays it over WebRTC (WHEP), and the relay
asks `allowed()` about every connection.

    enabled()                    the relay is configured (§13.1)
    offered(camera)              video can be asked of this camera's box now
    publish_url(camera)          the box's SRT address with a publish token (§13.3)
    read_info(camera, member)    {"whep", "token"} for the browser (§13.4)
    allowed(body)                the relay's auth call (§13.5)

Tokens are Django-signed with `.` between their parts, so they sit in an SRT stream id (which
splits on `:`) as they are.
"""

from __future__ import annotations

import re
from urllib.parse import urlencode

from django.conf import settings
from django.core import signing
from django.utils.crypto import constant_time_compare

from apps.vision import live
from apps.vision.models import Camera

PUBLISH_MAX_AGE = 10 * 60
READ_MAX_AGE = 60
SRT_LATENCY_US = 400_000
PATH = re.compile(r"^koz/(\d{1,10})$")
_PUBLISH = signing.TimestampSigner(salt="vision.video.publish", sep=".")
_READ = signing.TimestampSigner(salt="vision.video.read", sep=".")


def enabled() -> bool:
    passphrase = settings.KOZ_VIDEO_PASSPHRASE
    return bool(
        settings.KOZ_VIDEO_SRT and settings.KOZ_VIDEO_AUTH_SECRET and 10 <= len(passphrase) <= 79
    )


def path_of(camera_id: int) -> str:
    return f"koz/{camera_id}"


def offered(camera: Camera) -> bool:
    """The relay is there, the box is a real one that reported `video` in its last live report
    (§5.5: fresh for 30 s), and it is still paired."""
    agent = camera.agent
    if not enabled() or agent.demo or agent.removed_at is not None or not agent.paired:
        return False
    report = live.agent_report(agent.pk) or {}
    return bool(report.get("video"))


def publish_url(camera: Camera) -> str:
    token = _PUBLISH.sign_object({"c": camera.pk, "a": camera.agent_id}, compress=False)
    query = urlencode(
        {
            "streamid": f"publish:{path_of(camera.pk)}:box:{token}",
            "passphrase": settings.KOZ_VIDEO_PASSPHRASE,
            "pbkeylen": 32,
            "latency": SRT_LATENCY_US,
        },
        safe=":/",
    )
    return f"{settings.KOZ_VIDEO_SRT.rstrip('/')}?{query}"


def read_info(camera: Camera, member_id: int) -> dict:
    token = _READ.sign_object({"c": camera.pk, "m": member_id}, compress=False)
    base = settings.KOZ_VIDEO_WHEP.rstrip("/")
    return {"whep": f"{base}/{path_of(camera.pk)}/whep", "token": token}


def secret_ok(secret: str) -> bool:
    expected = settings.KOZ_VIDEO_AUTH_SECRET
    return bool(expected) and constant_time_compare(secret or "", expected)


def _unsign(signer: signing.TimestampSigner, token: str, max_age: int) -> dict | None:
    try:
        value = signer.unsign_object(token or "", max_age=max_age)
    except signing.BadSignature, ValueError, TypeError:
        return None
    return value if isinstance(value, dict) else None


def allowed(body: dict) -> bool:
    """§13.5: a box publishing its camera over SRT, or a viewer reading it over WebRTC."""
    if not enabled() or not isinstance(body, dict):
        return False
    match = PATH.match(str(body.get("path") or ""))
    if match is None:
        return False
    camera_id = int(match.group(1))
    action, protocol = body.get("action"), body.get("protocol")
    if action == "publish" and protocol == "srt":
        claim = _unsign(_PUBLISH, str(body.get("password") or ""), PUBLISH_MAX_AGE)
        if not claim or claim.get("c") != camera_id:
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
        if not claim or claim.get("c") != camera_id:
            return False
        return Camera.objects.filter(pk=camera_id, company__is_active=True).exists()
    return False
