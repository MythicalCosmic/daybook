"""Live video to Daybook's video relay (docs/KOZ.md §13.3).

While someone watches a camera as video, Daybook's ``live/`` answer names it with an SRT address.
The box then encodes that camera's latest pictures (masked, heads blurred under ``privacy_blur``,
like every picture it sends) to H.264 and publishes them as MPEG-TS over SRT, which the relay turns
into WebRTC for the browser.

The ``ffmpeg`` of imageio-ffmpeg encodes and speaks SRT. A thread per camera writes the latest
picture ``VIDEO_FPS`` times a second, repeating it when the camera gives fewer, so the stream's time
is wall time; a picture older than ``STALE_S`` is not sent (the viewer's player then notices the
stall instead of a frozen frame). A publish that fails starts again after 2 s, doubling up to 30 s,
with the latest address. The address carries a token and the passphrase: it is never logged, and
it is cut out of whatever ffmpeg says.
"""

from __future__ import annotations

import contextlib
import logging
import re
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable

import cv2
import numpy as np

from .recorder import NO_WINDOW, listed_encoders

log = logging.getLogger(__name__)

VIDEO_FPS = 15.0
MAX_WIDTH = 960
STALE_S = 5.0
RETRY_FIRST_S = 2.0
RETRY_MAX_S = 30.0
STEADY_S = 10.0  # a publish this long without a failure starts the next retry at 2 s again
STOP_AFTER_S = 8.0  # a camera no longer asked for stops this long after the last ask
BITRATE = "900k"
# Browsers' WebRTC wants H.264 constrained baseline without B-frames: libx264 says so exactly,
# OpenH264 makes nothing else. Both are in imageio-ffmpeg's builds for Windows and Linux.
LIVE_ENCODERS = ("libx264", "libopenh264")
_URL = re.compile(r"srt://\S+")


def live_encoder_args(name: str, fps: float = VIDEO_FPS) -> list[str]:
    gop = str(max(1, round(fps)))  # a keyframe every second: a viewer starts within one
    if name == "libx264":
        return [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-tune",
            "zerolatency",
            "-profile:v",
            "baseline",
            "-pix_fmt",
            "yuv420p",
            "-b:v",
            BITRATE,
            "-maxrate",
            BITRATE,
            "-bufsize",
            "450k",
            "-g",
            gop,
            "-keyint_min",
            gop,
            "-sc_threshold",
            "0",
            "-bf",
            "0",
        ]
    return [
        "-c:v",
        "libopenh264",
        "-pix_fmt",
        "yuv420p",
        "-b:v",
        BITRATE,
        "-g",
        gop,
    ]


def has_srt(ffmpeg: str) -> bool:
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-protocols"],
            capture_output=True,
            text=True,
            timeout=30,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    _head, _sep, outputs = result.stdout.partition("Output:")
    return "srt" in outputs.split()


def _encodes(ffmpeg: str, name: str) -> bool:
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=320x240:rate=15",
        "-frames:v",
        "15",
        "-an",
        *live_encoder_args(name),
        "-f",
        "mpegts",
        "-",
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=60, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and len(result.stdout) > 1000


def pick_live_encoder(ffmpeg: str | None) -> str | None:
    """The encoder for live video, or None when this ffmpeg can't publish it (no SRT, or no
    encoder that really works here): the box then doesn't offer video (§5.5)."""
    if not ffmpeg or not has_srt(ffmpeg):
        return None
    try:
        listed = listed_encoders(ffmpeg)
    except (OSError, subprocess.TimeoutExpired):
        return None
    for name in LIVE_ENCODERS:
        if name in listed and _encodes(ffmpeg, name):
            return name
    return None


def fit(image: np.ndarray, max_width: int = MAX_WIDTH) -> np.ndarray:
    """At most ``max_width`` wide, even sides (H.264 in 4:2:0 needs them), contiguous."""
    h, w = image.shape[:2]
    if w > max_width:
        h, w = round(h * max_width / w), max_width
        image = cv2.resize(image, (w - w % 2, h - h % 2), interpolation=cv2.INTER_AREA)
    elif w % 2 or h % 2:
        image = image[: h - h % 2, : w - w % 2]
    return np.ascontiguousarray(image)


def hidden(text: str) -> str:
    """ffmpeg's words without the address (its token and passphrase)."""
    return _URL.sub("srt://…", text)


class VideoPush:
    """One camera published to the relay while it is asked for (see the module)."""

    def __init__(
        self,
        key: str,
        ffmpeg: str,
        encoder: str,
        picture: Callable[[], np.ndarray | None],
        *,
        fps: float = VIDEO_FPS,
        clock: Callable[[], float] = time.monotonic,
        popen: Callable[..., subprocess.Popen] = subprocess.Popen,
    ) -> None:
        self.key = key
        self.ffmpeg = ffmpeg
        self.encoder = encoder
        self.picture = picture
        self.fps = fps
        self.clock = clock
        self.popen = popen
        self.url = ""  # set by the agent from every live/ answer
        self.error: str | None = None
        self._proc: subprocess.Popen | None = None
        self._size: tuple[int, int] | None = None
        self._opened_at = 0.0
        self._retry_at = 0.0
        self._backoff = RETRY_FIRST_S
        self._said: deque[str] = deque(maxlen=4)
        self._sent: deque[float] = deque(maxlen=max(2, round(fps * 3)))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- the agent's side -----------------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name=f"koz-video-{self.key}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        proc = self._proc
        if proc is not None:
            # ffmpeg ends on SIGTERM by closing the SRT connection, so the relay lets the viewers
            # go at once (Windows has no SIGTERM: there the relay notices within 10 s). A write
            # blocked on a stalled network ends here too.
            with contextlib.suppress(OSError):
                proc.terminate()
        if self._thread is not None:
            self._thread.join(timeout=5)
        if proc is not None and proc.poll() is None:
            with contextlib.suppress(OSError):
                proc.kill()
        self._close()

    @property
    def publishing(self) -> bool:
        return self._proc is not None

    def rate(self) -> float:
        """Pictures a second sent over the last 3 s."""
        now = self.clock()
        recent = [t for t in self._sent if now - t <= 3.0]
        if len(recent) < 2:
            return 0.0
        return round((len(recent) - 1) / max(1e-6, recent[-1] - recent[0]), 1)

    def status(self) -> dict:
        return {"fps": self.rate() if self.publishing else 0.0, "error": self.error}

    # --- the thread -----------------------------------------------------------------------

    def _run(self) -> None:
        period = 1.0 / self.fps
        due = self.clock()
        while not self._stop.is_set():
            now = self.clock()
            if now < due:
                self._stop.wait(due - now)
                continue
            due = due + period if now - due < 1.0 else now + period
            try:
                self.step(now)
            except Exception:  # never take the box down for a picture
                log.exception("%s: the video failed", self.key)
                self._fail("the video failed", now)
        self._close()

    def step(self, now: float) -> None:
        """Send the latest picture once (opening the publish when needed)."""
        image = self.picture()
        if image is None:
            return
        h, w = image.shape[:2]
        proc = self._proc
        if proc is not None and proc.poll() is not None:
            self._fail("the relay closed the video", now)
            return
        if proc is not None and (w, h) != self._size:
            self._close()  # a new size: a new stream
            proc = None
        if proc is None:
            if now < self._retry_at or not self.url:
                return
            proc = self._open(w, h, now)
            if proc is None:
                return
        try:
            proc.stdin.write(image.data)  # type: ignore[union-attr]
        except (BrokenPipeError, OSError, ValueError, AttributeError):
            self._fail("the relay closed the video", now)
            return
        self._sent.append(now)
        if now - self._opened_at >= STEADY_S:
            self._backoff = RETRY_FIRST_S
            self.error = None

    def _open(self, w: int, h: int, now: float) -> subprocess.Popen | None:
        cmd = [
            self.ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{w}x{h}",
            "-r",
            f"{self.fps:g}",
            "-i",
            "-",
            "-an",
            *live_encoder_args(self.encoder, self.fps),
            "-f",
            "mpegts",
            "-muxdelay",
            "0",
            "-muxpreload",
            "0",
            "-flush_packets",
            "1",
            self.url,
        ]
        try:
            proc = self.popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=NO_WINDOW,
            )
        except OSError as exc:
            self._fail(f"cannot start ffmpeg: {exc}", now)
            return None
        self._proc, self._size, self._opened_at = proc, (w, h), now
        if proc.stderr is not None:
            threading.Thread(
                target=self._listen, args=(proc,), name=f"koz-video-log-{self.key}", daemon=True
            ).start()
        log.info("%s: publishing live video (%dx%d, %s)", self.key, w, h, self.encoder)
        return proc

    def _listen(self, proc: subprocess.Popen) -> None:
        for raw in proc.stderr:  # type: ignore[union-attr]
            line = hidden(raw.decode("utf-8", "replace").strip())
            if line:
                self._said.append(line[:200])

    def _fail(self, reason: str, now: float) -> None:
        self._close()
        said = self._said[-1] if self._said else ""
        self.error = f"{reason}: {said}" if said else reason
        self._retry_at = now + self._backoff
        log.warning("%s: %s; again in %.0f s", self.key, self.error, self._backoff)
        self._backoff = min(RETRY_MAX_S, self._backoff * 2)

    def _close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=3)
