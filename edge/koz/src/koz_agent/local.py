"""The same-PC live view (contract §12): a dashboard open on this PC takes its pictures straight
from the box, 8–15 a second per camera, and they never leave the PC.

- ``origin_allowed``: who may read ``/local/*`` through a browser (§12.1).
- ``pack`` / ``unpack``: the stream's framing (§12.2): ``uint32`` big-endian length, the meta
  JSON, ``uint32`` big-endian length, the JPEG (empty for a ping).
- ``LiveHub``: which cameras the open streams want and how fast (the agent analyses those
  faster), and one JPEG per (camera, frame, width) shared by every stream.
"""

from __future__ import annotations

import json
import struct
import threading
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

import cv2
import numpy as np

from .annotate import outgoing

MAX_KEYS = 32
FPS_MIN, FPS_MAX, FPS_DEFAULT = 1.0, 15.0, 8.0
WIDTH_MIN, WIDTH_MAX, WIDTH_DEFAULT = 320, 1280, 640
PING_S = 2.0
JPEG_QUALITY = 78
LOOPBACK_NAMES = ("127.0.0.1", "localhost")
_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin_tuple(value: str) -> tuple[str, str, int | None] | None:
    try:
        parts = urlsplit(value.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
        return None
    return parts.scheme, parts.hostname.lower(), port or _DEFAULT_PORTS[parts.scheme]


def origin_allowed(origin: str | None, server: str | None) -> bool:
    """§12.1: no ``Origin`` (curl, the status page) is fine; otherwise only the paired Daybook's
    origin, ``http://127.0.0.1:<any port>`` and ``http://localhost:<any port>``."""
    if origin is None:
        return True
    if not origin.strip() or origin.strip() == "null":
        return False
    mine = _origin_tuple(origin)
    if mine is None:
        return False
    if server:
        theirs = _origin_tuple(server)
        if theirs is not None and theirs == mine:
            return True
    return mine[0] == "http" and mine[1] in LOOPBACK_NAMES


def pack(meta: dict, jpeg: bytes = b"") -> bytes:
    body = json.dumps(meta, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return struct.pack(">I", len(body)) + body + struct.pack(">I", len(jpeg)) + jpeg


def unpack(data: bytes) -> tuple[list[tuple[dict, bytes]], bytes]:
    """Complete messages in ``data`` and the bytes left over (tests, tools)."""
    out, i = [], 0
    while True:
        if len(data) - i < 4:
            break
        (meta_len,) = struct.unpack_from(">I", data, i)
        if len(data) - i < 4 + meta_len + 4:
            break
        meta = json.loads(data[i + 4 : i + 4 + meta_len].decode("utf-8"))
        (jpeg_len,) = struct.unpack_from(">I", data, i + 4 + meta_len)
        end = i + 8 + meta_len + jpeg_len
        if len(data) < end:
            break
        out.append((meta, data[i + 8 + meta_len : end]))
        i = end
    return out, data[i:]


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def parse_stream_query(query: str, known: set[str] | dict) -> tuple[list[str], float, int]:
    """``keys`` (known ones, first 32, no repeats), ``fps`` 1–15 (8) and ``width`` 320–1280
    (640) of a ``/local/stream`` request."""
    params = parse_qs(query or "")
    keys: list[str] = []
    for raw in ",".join(params.get("keys", [])).split(","):
        key = raw.strip()
        if key and key in known and key not in keys:
            keys.append(key)
        if len(keys) >= MAX_KEYS:
            break
    try:
        fps = _clamp(float(params.get("fps", [FPS_DEFAULT])[0]), FPS_MIN, FPS_MAX)
    except (TypeError, ValueError):
        fps = FPS_DEFAULT
    try:
        width = int(
            _clamp(int(float(params.get("width", [WIDTH_DEFAULT])[0])), WIDTH_MIN, WIDTH_MAX)
        )
    except (TypeError, ValueError):
        width = WIDTH_DEFAULT
    return keys, fps, width


def ping(at: str) -> bytes:
    return pack({"ping": True, "at": at})


@dataclass
class LiveState:
    """What a stream may show of one camera right now (taken under the agent's lock)."""

    seq: int
    image: np.ndarray
    analysed: bool
    meta: dict  # everything of §12.2 but the picture's own w/h
    people: list = field(default_factory=list)  # Person objects, for the head blur
    zones: object = None
    blur: bool = False
    predicted: bool = False


class LiveHub:
    def __init__(self, on_change=None) -> None:
        self._on_change = on_change
        self._lock = threading.Lock()
        self._subs: dict[int, tuple[tuple[str, ...], float]] = {}
        self._next_id = 1
        self._cache: dict[tuple[str, int], tuple[tuple, bytes]] = {}
        self._cond = threading.Condition()
        self._version = 0
        self.encoded = 0  # JPEGs made (for the status page and tests)

    # --- who watches ----------------------------------------------------------------------

    def subscribe(self, keys: list[str], fps: float) -> int:
        with self._lock:
            sid = self._next_id
            self._next_id += 1
            self._subs[sid] = (tuple(keys), float(fps))
        if self._on_change:
            self._on_change()
        return sid

    def unsubscribe(self, sid: int) -> None:
        with self._lock:
            known = self._subs.pop(sid, None) is not None
        if known and self._on_change:
            self._on_change()

    def wanted_fps(self) -> dict[str, float]:
        """The fastest rate any open stream wants, per camera."""
        wanted: dict[str, float] = {}
        with self._lock:
            for keys, fps in self._subs.values():
                for key in keys:
                    wanted[key] = max(wanted.get(key, 0.0), fps)
        return wanted

    @property
    def streams(self) -> int:
        with self._lock:
            return len(self._subs)

    # --- new frames -----------------------------------------------------------------------

    def notify(self) -> None:
        with self._cond:
            self._version += 1
            self._cond.notify_all()

    @property
    def version(self) -> int:
        return self._version

    def wait(self, version: int, timeout: float) -> int:
        with self._cond:
            if self._version == version:
                self._cond.wait(timeout)
            return self._version

    # --- the shared JPEGs -----------------------------------------------------------------

    def message(self, key: str, width: int, state: LiveState | None) -> tuple[tuple, bytes] | None:
        """The packed message of a camera's current frame at ``width``, encoded once and shared.
        Returns (identity, bytes); a stream sends it when the identity changed."""
        if state is None:
            return None
        identity = (state.seq, state.analysed, state.blur, state.predicted)
        cache_key = (key, width, state.predicted)
        with self._lock:
            hit = self._cache.get(cache_key)
            if hit is not None and hit[0] == identity:
                return hit
        image = state.image
        h, w = image.shape[:2]
        if w > width:
            # INTER_AREA only when shrinking a lot; INTER_LINEAR is several times cheaper
            how = cv2.INTER_AREA if width * 2 < w else cv2.INTER_LINEAR
            image = cv2.resize(image, (width, max(1, round(h * width / w))), interpolation=how)
        image = outgoing(image, state.zones, state.people, privacy_blur=state.blur)
        ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        if not ok:
            return None
        meta = dict(state.meta)
        meta["w"], meta["h"] = int(image.shape[1]), int(image.shape[0])
        packed = (identity, pack(meta, buf.tobytes()))
        with self._lock:
            self._cache[cache_key] = packed
            self.encoded += 1
        return packed
