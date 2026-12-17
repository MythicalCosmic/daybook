"""Live video to Daybook's video relay (docs/KOZ.md §13.3).

While someone watches a camera as video, Daybook's ``live/`` answer names it with a quality (``hd``
for the camera in focus, ``sd`` for the wall's tiles) and an SRT address. The box then encodes that
camera's latest pictures to H.264 and publishes them as MPEG-TS over SRT, which the relay turns into
WebRTC for the browser: a push per camera and quality, both qualities made from the same pictures.

Every picture is the camera's latest at the quality's size, masked, heads blurred under
``privacy_blur``, and with **the people's boxes drawn in** where they are in that very picture
(``video_v: 2``): between two analyses the boxes follow the people by optical flow
(:mod:`koz_agent.motion`), so they never trail behind or sit beside them as boxes sent apart from
the video would; :mod:`koz_agent.overlay` draws them as the dashboard does.

The ``ffmpeg`` of imageio-ffmpeg encodes and speaks SRT. A thread per push writes a picture at the
quality's frame rate, repeating the latest when the camera gives fewer, so the stream's time is
wall time; a picture older than ``STALE_S`` is not sent (the viewer's player then notices the stall
instead of a frozen frame). A publish that fails starts again after 2 s, doubling up to 30 s, with
the latest address. Starting and stopping never wait for ffmpeg (the agent's control lane calls
them). The address carries a token and the passphrase: it is never logged, and it is cut out of
whatever ffmpeg says.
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
from dataclasses import dataclass

import cv2
import numpy as np

from .analysis import FrameResult
from .annotate import apply_masks, blur_heads
from .frames import Frame
from .motion import FLOW_WIDTH, Follower, flow_picture
from .overlay import draw_people
from .recorder import NO_WINDOW, listed_encoders
from .rules import Rules
from .zones import ZoneSet

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Quality:
    """One of the two qualities a camera is published in (§13)."""

    name: str
    max_width: int
    fps: float
    bitrate: str
    maxrate: str
    bufsize: str
    preset: str  # libx264's: what a picture costs (measured in the commit adding qualities)
    threads: int  # its own threads: a frame this small gains little from more, at a cost

    @property
    def gop(self) -> int:
        """A keyframe every second: a new viewer starts within one."""
        return max(1, round(self.fps))


HD = Quality("hd", 960, 15.0, "1000k", "1200k", "1200k", "veryfast", 2)
SD = Quality("sd", 480, 8.0, "300k", "360k", "400k", "ultrafast", 1)  # up to 10 at once
QUALITIES = {q.name: q for q in (HD, SD)}
VIDEO_V = 2  # §5.5 ``video_v``: both qualities, the boxes drawn in
VIDEO_FPS = HD.fps  # the most pictures a second a camera's video needs
MAX_WIDTH = HD.max_width
STALE_S = 5.0
RETRY_FIRST_S = 2.0
RETRY_MAX_S = 30.0
STEADY_S = 10.0  # a publish this long without a failure starts the next retry at 2 s again
STOP_AFTER_S = 8.0  # a quality no longer asked for stops this long after the last ask
SLOW_SHARE = 0.7  # a quality that sends fewer than this share of its frames…
SLOW_WINDOW_S = 10.0  # …over this long is ``slow``
# Browsers' WebRTC wants H.264 constrained baseline without B-frames: libx264 says so exactly,
# OpenH264 makes nothing else. Both are in imageio-ffmpeg's builds for Windows and Linux.
LIVE_ENCODERS = ("libx264", "libopenh264")
_URL = re.compile(r"srt://\S+")


def live_encoder_args(name: str, quality: Quality = HD) -> list[str]:
    gop = str(quality.gop)
    rate = ["-b:v", quality.bitrate, "-maxrate", quality.maxrate]
    if name == "libx264":
        return [
            "-c:v",
            "libx264",
            "-preset",
            quality.preset,
            "-threads",
            str(quality.threads),
            "-tune",
            "zerolatency",
            "-profile:v",
            "baseline",
            "-pix_fmt",
            "yuv420p",
            *rate,
            "-bufsize",
            quality.bufsize,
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
        "-profile:v",
        "constrained_baseline",
        "-rc_mode",
        "bitrate",
        "-pix_fmt",
        "yuv420p",
        *rate,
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


class VideoScene:
    """The pictures of one camera's video, in any quality (see the module): its people followed
    from picture to picture once, whichever qualities ask. Safe to call from every push's thread."""

    def __init__(self) -> None:
        self.follower = Follower()
        self.lock = threading.Lock()
        self.seq = -1  # the camera's picture the boxes are on
        self.analysed_seq = -1  # the analysed picture whose boxes were applied last
        self._sized: dict[int, np.ndarray] = {}  # the current picture at each width asked
        self._pills: dict[int, dict[int, str]] = {}  # where each pill went, per width

    def picture(
        self,
        quality: Quality,
        frame: Frame,
        analysed: Frame | None,
        result: FrameResult | None,
        zones: ZoneSet,
        rules: Rules,
        now: float,
    ) -> np.ndarray:
        """``frame`` as ``quality`` shows it at ``now``: masked, heads blurred where the people
        are in it (under ``privacy_blur``), their boxes drawn in. ``result`` is the camera's
        fresh analysis of ``analysed`` (None: no boxes)."""
        with self.lock:
            if frame.seq != self.seq:
                self.seq = frame.seq
                small = fit(frame.image, FLOW_WIDTH)
                self._sized = {FLOW_WIDTH: small}
                self.follower.step(flow_picture(small), frame.t, now)
            if result is None or analysed is None:
                self.follower.fade_all(now)
            elif analysed.seq != self.analysed_seq and analysed.seq <= frame.seq:
                self.analysed_seq = analysed.seq
                then = None if analysed.seq == frame.seq else flow_picture(analysed.image)
                self.follower.analysed(result, then, now)
            base = self._sized.get(quality.max_width)
            if base is None:
                base = self._sized[quality.max_width] = fit(frame.image, quality.max_width)
            people = self.follower.shown(now)
            pills = self._pills.setdefault(quality.max_width, {})
        out = apply_masks(base, zones)  # masks first, then the blur, then the boxes (§13.3)
        if out is base:
            out = base.copy()
        if rules.privacy_blur and people:
            blur_heads(out, people)
        if people:
            draw_people(
                out,
                people,
                wait_rule_s=rules.queue_wait_s,
                neutral=not zones.has_staff,
                memory=pills,
            )
        return out


class VideoPush:
    """One camera in one quality, published to the relay while it is asked for."""

    def __init__(
        self,
        key: str,
        ffmpeg: str,
        encoder: str,
        picture: Callable[[], np.ndarray | None],
        *,
        quality: Quality = HD,
        clock: Callable[[], float] = time.monotonic,
        popen: Callable[..., subprocess.Popen] | None = None,
    ) -> None:
        self.key = key
        self.ffmpeg = ffmpeg
        self.encoder = encoder
        self.picture = picture
        self.quality = quality
        self.fps = quality.fps
        self.clock = clock
        self.popen = popen or subprocess.Popen
        self.url = ""  # set by the agent from every live/ answer
        self.error: str | None = None
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._size: tuple[int, int] | None = None
        self._opened_at = 0.0
        self._streak = 0  # pictures written since the publish opened or the camera came back
        self._flowing_at: float | None = None  # when a second of them had gone
        self._retry_at = 0.0
        self._backoff = RETRY_FIRST_S
        self._said: deque[str] = deque(maxlen=4)
        self._sent: deque[float] = deque(maxlen=round(self.fps * (SLOW_WINDOW_S + 2)))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def name(self) -> str:
        return f"{self.key} {self.quality.name}"

    # --- the agent's side -----------------------------------------------------------------

    def start(self) -> None:
        """Start publishing on a thread of its own (returns at once)."""
        self._thread = threading.Thread(
            target=self._run, name=f"koz-video-{self.key}-{self.quality.name}", daemon=True
        )
        self._thread.start()

    def stop(self, wait: bool = True) -> None:
        """Stop publishing, from any thread. ``wait``: until ffmpeg has ended (at most a few
        seconds); without it the push's own thread ends ffmpeg."""
        self._stop.set()
        with self._lock:
            proc = self._proc
        if proc is not None:
            # ffmpeg ends on SIGTERM by closing the SRT connection, so the relay lets the viewers
            # go at once (Windows has no SIGTERM: there the relay notices within 10 s). A write
            # blocked on a stalled network ends here too.
            with contextlib.suppress(OSError):
                proc.terminate()
        if not wait:
            return
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)
        if proc is not None and proc.poll() is None:
            with contextlib.suppress(OSError):
                proc.kill()
        self._close()

    @property
    def publishing(self) -> bool:
        return self._proc is not None

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def rate(self) -> float:
        """Pictures a second sent over the last 3 s."""
        now = self.clock()
        recent = [t for t in list(self._sent) if now - t <= 3.0]  # list(): another thread appends
        if len(recent) < 2:
            return 0.0
        return round((len(recent) - 1) / max(1e-6, recent[-1] - recent[0]), 1)

    def state(self) -> str:
        """§5.5: ``starting`` until pictures flow (or while the camera has none: that is no
        reason to hold back other video), ``live``, ``slow`` when it sent fewer than 70 % of its
        frames over the last 10 s, ``failed`` while it waits to try again."""
        now = self.clock()
        if not self.publishing:
            return "failed" if self.error and now < self._retry_at else "starting"
        flowing = self._flowing_at
        if flowing is None:
            return "starting"
        if now - flowing >= SLOW_WINDOW_S:
            sent = sum(1 for t in list(self._sent) if now - t <= SLOW_WINDOW_S)
            if sent < SLOW_SHARE * self.fps * SLOW_WINDOW_S:
                return "slow"
        return "live"

    def status(self) -> dict:
        return {
            "fps": self.rate() if self.publishing else 0.0,
            "state": self.state(),
            "error": self.error,
        }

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
                log.exception("%s: the video failed", self.name)
                self._fail("the video failed", now)
        self._close()

    def step(self, now: float) -> None:
        """Send the latest picture once (opening the publish when needed)."""
        image = self.picture()
        if image is None:
            self._streak, self._flowing_at = 0, None  # judged again once pictures come back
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
            if now < self._retry_at or not self.url or self._stop.is_set():
                return
            proc = self._open(w, h, now)
            if proc is None:
                return
        try:
            proc.stdin.write(image.data)  # type: ignore[union-attr]
        except (BrokenPipeError, OSError, ValueError, AttributeError):
            if not self._stop.is_set():
                self._fail("the relay closed the video", now)
            return
        self._sent.append(now)
        self._streak += 1
        if self._flowing_at is None and self._streak >= self.quality.gop:
            self._flowing_at = now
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
            *live_encoder_args(self.encoder, self.quality),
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
        with self._lock:
            self._proc, self._size, self._opened_at = proc, (w, h), now
            self._streak, self._flowing_at = 0, None
        if self._stop.is_set():  # stopped while it opened: end it now
            with contextlib.suppress(OSError):
                proc.terminate()
        if proc.stderr is not None:
            threading.Thread(
                target=self._listen, args=(proc,), name=f"koz-video-log-{self.key}", daemon=True
            ).start()
        log.info("%s: publishing live video (%dx%d, %s)", self.name, w, h, self.encoder)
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
        log.warning("%s: %s; again in %.0f s", self.name, self.error, self._backoff)
        self._backoff = min(RETRY_MAX_S, self._backoff * 2)

    def _close(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
            self._flowing_at = None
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


class CameraVideo:
    """One camera's live video: a push per quality Daybook asks for, made from the same pictures
    (one ``VideoScene``). ``picture(quality)`` gives the picture to send now."""

    def __init__(
        self,
        key: str,
        ffmpeg: str,
        encoder: str,
        picture: Callable[[Quality], np.ndarray | None],
        *,
        clock: Callable[[], float] = time.monotonic,
        popen: Callable[..., subprocess.Popen] | None = None,
    ) -> None:
        self.key = key
        self.ffmpeg = ffmpeg
        self.encoder = encoder
        self.picture = picture
        self.clock = clock
        self.popen = popen
        self.scene = VideoScene()
        self.pushes: dict[str, VideoPush] = {}

    def ask(self, urls: dict[str, str]) -> None:
        """Publish exactly these qualities (name → address): start the new ones, give the others
        their latest address and stop the rest, never waiting for ffmpeg."""
        for name in [q for q in self.pushes if q not in urls]:
            push = self.pushes.pop(name)
            push.stop(wait=False)
            log.info("%s: live video stopped", push.name)
        for name, url in urls.items():
            quality = QUALITIES.get(name)
            if quality is None:
                continue
            push = self.pushes.get(name)
            if push is None:
                push = VideoPush(
                    self.key,
                    self.ffmpeg,
                    self.encoder,
                    lambda quality=quality: self.picture(quality),
                    quality=quality,
                    clock=self.clock,
                    popen=self.popen,
                )
                push.url = url
                self.pushes[name] = push
                push.start()
            else:
                push.url = url

    @property
    def fps(self) -> float:
        """The most pictures a second its pushes need."""
        return max((push.fps for push in self.pushes.values()), default=0.0)

    def states(self) -> dict[str, str]:
        """§5.5 ``cameras[].video``: each quality's state."""
        return {name: push.state() for name, push in sorted(self.pushes.items())}

    def status(self) -> dict:
        """The status page's ``video`` (§13.3)."""
        return {name: push.status() for name, push in sorted(self.pushes.items())}

    def stop(self, wait: bool = False) -> None:
        """Stop every push, from any thread, without waiting for their ffmpeg unless ``wait``
        (each push's thread ends its own). Called without arguments on the control lane, also
        when the lanes' ``Stopper`` has wrapped it."""
        pushes = list(self.pushes.values())
        for push in pushes:
            push.stop(wait=False)
        if wait:
            for push in pushes:
                push.stop(wait=True)
