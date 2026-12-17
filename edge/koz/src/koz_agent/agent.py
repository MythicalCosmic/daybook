"""The agent itself: analysis, reports to Daybook, the recorder and clip jobs.

Work is split into steps that a test can drive with a ``FakeClock`` (``tick``, ``record_tick``,
``net_tick``, ``clip_tick``); a real run calls each step in a loop on a thread of its own, so a
slow network never holds up the analysis. The network itself is three lanes (§14.8:
``control_tick``, ``pictures_tick``, ``bulk_tick``), each on its own thread in a real run, so a
slow snapshot or upload never holds up ``live/``; ``net_tick`` runs the three once, in order.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from . import __version__
from .analysis import CameraAnalyzer, FrameResult
from .annotate import alert_photo, apply_masks, encode_jpeg, outgoing, preview
from .client import DaybookClient, DaybookError, OfflineError, RevokedError
from .clock import Clock, iso, iso_ms, parse_iso
from .cpu import CpuMeter
from .detectors import Detector
from .frames import Frame
from .health import Supervision
from .health import payload as health_payload
from .heat import Heatmaps
from .incidents import IncidentEngine
from .lanes import LANES, Lane, Stopper, Turns, pushes_in
from .local import LiveHub, LiveState
from .outbox import Outbox
from .recorder import Clip, ClipError, Recorder
from .rules import Rules
from .scheduler import InferenceScheduler
from .sources import Source
from .stats import MinuteAggregator
from .video import QUALITIES, STALE_S, STOP_AFTER_S, VIDEO_FPS, VIDEO_V, CameraVideo, Quality
from .zones import ZoneSet

log = logging.getLogger(__name__)

LIVE_EVERY_S = 5.0
# while the live page is open (``fast``) or someone watches a camera (§5.5): a camera opened on
# that page starts within about a second
LIVE_WATCHED_S = 1.0
BOXES_EVERY_S = 0.25  # the boxes over a live video (§5.6): at most 4 a second
INVENTORY_EVERY_S = 600.0
CONFIG_EVERY_S = 600.0
SNAPSHOT_EVERY_S = 600.0
SNAPSHOT_SOON_S = 2.0
SNAPSHOT_RETRY_S = 30.0  # a camera with no picture (an empty NVR channel): 2, 4, 8, 16, 30 s…
STATS_FLUSH_EVERY_S = 5.0
OFFLINE_PAUSE_S = 10.0
FRESH_RESULT_S = 10.0
# Counter cameras (or any with a queue zone), where every person counts, get the precise model
# when the box has one (§12.4): at most this many, analysed at most this often.
PRECISE_MAX = 3
PRECISE_MAX_FPS = 2.5
CLIP_GRACE_S = 2.0
FRAME_MAX_BYTES = 400_000
FRAME_MAX_WIDTH = 960
FRAME_MAX_AGE_S = 1.0  # a picture not sent within 1 s gives way to the next (§14.8)
SNAPSHOT_MAX_BYTES = 1_500_000
START_STAGGER_S = 0.15
STREAM_IDLE_S = 20.0  # an NVR camera nobody needs is closed after this long (§14.7)
SIZE_NEWS_S = 30.0  # a camera's size learnt later goes to Daybook within this (the inventory)
PREDICT_MAX_S = 1.0  # predicted frames (§12.2 ``predict=1``) at most this long after analysis
PREDICT_SHIFT_S = 0.6  # and boxes moved by at most this much of their velocity


@dataclass
class CameraConfig:
    """What Daybook says about a camera (or, before pairing, the scene's suggestion)."""

    id: int | None = None
    name: str | None = None
    role: str = "other"
    enabled: bool = False
    zones: list = field(default_factory=list)
    register_id: int | None = None

    @classmethod
    def from_server(cls, data: dict) -> CameraConfig:
        return cls(
            id=data.get("id"),
            name=data.get("name"),
            role=data.get("role") or "other",
            enabled=bool(data.get("enabled")),
            zones=list(data.get("zones") or []),
            register_id=data.get("register_id"),
        )


class Cam:
    """One camera's moving parts."""

    def __init__(self, source: Source, detector: Detector) -> None:
        self.source = source
        self.key = source.key
        self.detector = detector  # the one it uses now
        self.base_detector = detector  # its own; the agent may lend it the precise one
        self.cfg = CameraConfig()
        self.zones = ZoneSet()
        self.analyzer = CameraAnalyzer()
        self.stats = MinuteAggregator(self.key)
        self.incidents = IncidentEngine(self.key)
        self.last_seq = -1
        self.frame: Frame | None = None  # the frame of ``result``
        self.result: FrameResult | None = None
        self.analysed: deque[float] = deque(maxlen=64)
        self.day: int | None = None
        self.entered_today = 0
        self.exited_today = 0
        self.snapshot_due_at: float | None = 0.0
        self.last_snapshot_at: float | None = None
        self.snapshot_misses = 0  # tries in a row with no picture
        self.last_frame_sent_at = -1e9
        self.frame_sent_seq = -1
        self.boxes_sent_at = -1e9  # the boxes of a live video (§13.3)
        self.boxes_sent_seq = -1
        self.next_record_at = 0.0
        self.error: str | None = None
        self.needed_at = 0.0  # when its stream was last needed (§14.7)
        self.sent_size: tuple[int, int] | None = None  # the size the last inventory told
        self.snapshot_jpeg: bytes | None = None  # its last snapshot (the status page, closed)

    @property
    def name(self) -> str:
        return self.cfg.name or self.source.name

    def fps(self, now: float) -> float:
        recent = [t for t in self.analysed if now - t <= 5.0]
        if len(recent) < 2:
            return 0.0
        span = max(recent[-1] - recent[0], 1e-6)
        return round((len(recent) - 1) / span, 1)

    def fresh_result(self, now: float) -> FrameResult | None:
        if self.result is None or now - self.result.t > FRESH_RESULT_S:
            return None
        return self.result


def _moved(person, shift_s: float, gap_s: float):
    """A person ``gap_s`` after their analysed frame: the box moved by ``shift_s`` of their
    velocity (kept inside the picture), their age and wait grown by the gap."""
    dx, dy = person.vx * shift_s, person.vy * shift_s
    x1, y1, x2, y2 = person.box
    dx = min(max(dx, -x1), 1.0 - x2)
    dy = min(max(dy, -y1), 1.0 - y2)
    return replace(
        person,
        box=(x1 + dx, y1 + dy, x2 + dx, y2 + dy),
        foot=(person.foot[0] + dx, person.foot[1] + dy),
        age_s=person.age_s + gap_s,
        wait_s=person.wait_s + gap_s if person.wait_s is not None else None,
    )


class Agent:
    def __init__(
        self,
        *,
        clock: Clock,
        sources: list[Source],
        detector_for: Callable[[Source], Detector],
        client: DaybookClient | None = None,
        outbox: Outbox | None = None,
        recorder: Recorder | None = None,
        defaults: dict[str, CameraConfig] | None = None,
        max_inferences_per_s: float = 6.0,
        lang: str = "uz",
        config_cache: Path | None = None,
        nvr_clip: Callable[[Cam, float, float], Clip] | None = None,
        nvr_snapshot: Callable[[Cam], bytes | None] | None = None,
        detector_name: str = "sim",
        encoder: str | None = None,
        max_live_fps: float = 4.0,
        device: str = "cpu",
        workers: int = 1,
        precise_detector: Detector | None = None,
        precise_cost: float = 1.0,
        ffmpeg: str | None = None,
        video_encoder: str | None = None,
    ) -> None:
        self.clock = clock
        self.client = client
        self.outbox = outbox
        self.recorder = recorder
        self.lang = lang
        self.config_cache = config_cache
        self.nvr_clip = nvr_clip
        self.nvr_snapshot = nvr_snapshot
        self.detector_name = detector_name
        self.encoder = encoder
        self.device = device
        self.max_live_fps = max(1.0, float(max_live_fps))
        self.workers = max(1, int(workers))
        self.precise_detector = precise_detector
        self.precise_cost = max(1.0, float(precise_cost))
        self.precise: set[str] = set()  # the cameras on the precise detector now
        # §13: live video to Daybook's relay, while someone watches a camera as video
        self.ffmpeg = ffmpeg
        self.video_encoder = video_encoder
        self.video: dict[str, CameraVideo] = {}  # by camera: its pushes, a quality each
        self.video_asked: dict[tuple[str, str], tuple[str, float]] = {}  # (key, q) -> (url, at)
        self._busy: set[str] = set()  # cameras a worker is analysing right now
        self.defaults = defaults or {}
        self.lock = threading.RLock()
        # §12: streams to a dashboard on this PC, and where people stood today
        self.hub = LiveHub(on_change=self._watchers_changed)
        self.heat = Heatmaps()
        self.cams: dict[str, Cam] = {s.key: Cam(s, detector_for(s)) for s in sources}
        self.rules = Rules()
        self.scheduler = InferenceScheduler(max_inferences_per_s)
        self.watch: set[str] = set()
        self.jobs_flag = False
        self.config_version: str | None = None
        self.agent_info: dict | None = None
        self.pending_clips: dict[int, dict] = {}
        self.events_log: deque[dict] = deque(maxlen=40)
        self.started_at = clock.time()
        self.net_state = "unpaired" if client is None else "starting"
        self.net_error: str | None = None
        self.lanes = {name: Lane(name) for name in LANES}  # §14.8
        self.fast = False  # live/ said someone has this branch's live page open (§5.5)
        self.turns = Turns()  # when each loop last turned, for the heartbeat (§14.1)
        self._stopper: Stopper | None = None  # a real run stops video pushes off the control lane
        self.counters = {
            "frames_sent": 0,
            "snapshots_sent": 0,
            "events_sent": 0,
            "minutes_sent": 0,
            "clips_sent": 0,
            "clips_failed": 0,
            "lives_sent": 0,
            "boxes_sent": 0,
        }
        self.server_skew_s: float | None = None
        self.hardware: dict | None = None  # this PC and the detector plan (§12.4), from ``run``
        self.supervision = Supervision()  # what the supervisor said (``run`` gives its own)
        self._health_sent: list[dict] = []  # the pauses in the live/ on its way
        self.cpu = CpuMeter()
        self._cpu_value = 0
        self._cpu_at = -1e9
        self._next = {
            "live": 0.0,
            "inventory": 0.0,
            "config": 0.0,
            "stats": 0.0,
            "housekeeping": 0.0,
            "purge": 0.0,
        }
        self._need_inventory = True
        self._need_config = True
        self._inventory_sent = False  # pictures and bulk wait for Daybook to know the cameras
        self._streams_lock = threading.Lock()
        for cam in self.cams.values():
            cam.needed_at = self.started_at
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

        cached = False
        if client is not None and config_cache is not None and config_cache.exists():
            try:
                self.apply_config(
                    json.loads(config_cache.read_text(encoding="utf-8")), from_cache=True
                )
                cached = True
            except (OSError, ValueError) as exc:
                log.warning("cannot read the cached config: %s", exc)
        if not cached:
            # Until Daybook has sent a config, the generated scene uses its own zones (real
            # cameras stay off: only the owner can switch them on).
            for key, cfg in self.defaults.items():
                if key in self.cams:
                    self._set_cam_config(self.cams[key], cfg, clock.time())
        # whether the box knows which cameras are enabled (a config, or the scene's own)
        self.config_known = cached or any(key in self.cams for key in self.defaults)
        self._apply_rules()

    # --- configuration --------------------------------------------------------------------

    @property
    def paired(self) -> bool:
        return self.client is not None

    def apply_config(self, cfg: dict, *, from_cache: bool = False) -> None:
        now = self.clock.time()
        with self.lock:
            self.rules = Rules.from_dict(cfg.get("rules"))
            self.agent_info = cfg.get("agent") or self.agent_info
            known = {c.get("key"): c for c in cfg.get("cameras") or [] if isinstance(c, dict)}
            for key, cam in self.cams.items():
                data = known.get(key)
                self._set_cam_config(
                    cam, CameraConfig.from_server(data) if data else CameraConfig(), now
                )
            for key in cfg.get("snapshot_requested") or []:
                self._snapshot_soon(key, now)
            self.config_version = cfg.get("config_version")
            self.config_known = True
            self._apply_rules()
        self.streams_tick(now)
        if not from_cache and self.config_cache is not None:
            try:
                self.config_cache.parent.mkdir(parents=True, exist_ok=True)
                self.config_cache.write_text(json.dumps(cfg), encoding="utf-8")
            except OSError as exc:
                log.warning("cannot cache the config: %s", exc)

    def _set_cam_config(self, cam: Cam, cfg: CameraConfig, now: float) -> None:
        cam.cfg = cfg
        cam.zones = ZoneSet.from_json(cfg.zones)
        cam.analyzer.set_zones(cam.zones)
        events = cam.incidents.configure(
            self.rules,
            is_counter=cfg.enabled and cfg.role == "counter",
            has_queue=cam.zones.has_queue,
            has_staff=cam.zones.has_staff,
            at=now,
        )
        self._queue_events(cam, events, None, now)

    def _apply_rules(self) -> None:
        enabled = {k: c for k, c in self.cams.items() if c.cfg.enabled}
        # A camera on a same-PC stream is analysed at the stream's rate (§12.2), capped by
        # max_live_fps; the scheduler's total budget still holds for all cameras together.
        wanted = self.hub.wanted_fps()
        self.precise = self._precise_keys(enabled)
        for key, cam in self.cams.items():
            cam.detector = self.precise_detector if key in self.precise else cam.base_detector
        rates = {
            k: max(self.rules.analysis_fps, min(wanted.get(k, 0.0), self.max_live_fps))
            for k in enabled
        }
        for key in self.precise:
            rates[key] = min(rates[key], max(self.rules.analysis_fps, PRECISE_MAX_FPS))
        self.scheduler.set_cameras(rates, dict.fromkeys(self.precise, self.precise_cost))
        for key, cam in self.cams.items():  # pictures as often as a stream shows them
            if hasattr(cam.source, "want_fps"):
                # a little above the stream's rate: a 15/s camera then gives 12/s, not 7.5
                as_video = VIDEO_FPS + 1.0 if key in self.video else 0.0
                cam.source.want_fps = min(25.0, max(8.0, wanted.get(key, 0.0) * 1.3, as_video))
        for cam in self.cams.values():
            cam.incidents.rules = self.rules
            cam.analyzer.uniform = (self.rules.staff_uniform, self.rules.staff_uniform_extra)
        if self.recorder is not None:
            keys = {k for k, c in enabled.items() if c.cfg.role == "counter"}
            self.recorder.set_cameras(
                keys if self.rules.record_counter else set(), self.rules.record_hours
            )

    def _precise_keys(self, enabled: dict[str, Cam]) -> set[str]:
        """The cameras for the precise detector: counters first, then queue zones, by key."""
        if self.precise_detector is None:
            return set()
        wanted = [
            (c.cfg.role != "counter", key)
            for key, c in enabled.items()
            if c.source.kind != "sim" and (c.cfg.role == "counter" or c.zones.has_queue)
        ]
        return {key for _rank, key in sorted(wanted)[:PRECISE_MAX]}

    def _watchers_changed(self) -> None:
        with self.lock:
            self._apply_rules()
        self.streams_tick()

    def planned_cameras(self) -> int:
        """The cameras the detector plan is made for (§12.4): the enabled ones, or every camera
        while the box can't tell (no config yet)."""
        with self.lock:
            if not self.config_known:
                return len(self.cams)
            return sum(1 for cam in self.cams.values() if cam.cfg.enabled)

    def set_detectors(
        self,
        detector_for: Callable[[Source], Detector],
        *,
        precise: Detector | None = None,
        precise_cost: float = 1.0,
        budget: float | None = None,
        workers: int | None = None,
        name: str | None = None,
    ) -> None:
        """A new detector plan (§12.4: measured at the start, chosen again when the number of
        enabled cameras changes). Each camera's next analysis uses it."""
        with self.lock:
            for cam in self.cams.values():
                cam.base_detector = detector_for(cam.source)
            self.precise_detector = precise
            self.precise_cost = max(1.0, float(precise_cost))
            if budget:
                self.scheduler.max_per_s = max(0.1, float(budget))
            if name:
                self.detector_name = name
            self._apply_rules()
        if workers and workers > self.workers:
            running = sum(t.name.startswith("koz-analysis-") for t in self._threads)
            self.workers = int(workers)
            if running:  # started already: the new plan's extra workers start now
                for _ in range(self.workers - running):
                    self._start_analysis_worker()

    # --- only the streams it needs (§14.7) -------------------------------------------------

    def needed_streams(self) -> set[str]:
        """The cameras whose stream must be open: enabled (analysed), watched (frames or video,
        here or through Daybook), recorded, or with a clip to cut."""
        with self.lock:
            keys = {key for key, cam in self.cams.items() if cam.cfg.enabled}
            keys |= self.watch
            keys |= _camera_keys(self.video) | _camera_keys(self.video_asked)
            keys |= {str(job.get("key")) for job in self.pending_clips.values()}
            if self.recorder is not None:
                keys |= self.recorder.wanted
        keys |= set(self.hub.wanted_fps())
        return keys

    def streams_tick(self, now: float | None = None) -> None:
        """Open a closed camera that is needed at once; close one nobody has needed for
        ``STREAM_IDLE_S`` (its snapshot then comes from the NVR's own picture)."""
        now = self.clock.time() if now is None else now
        needed = self.needed_streams()
        with self._streams_lock:
            for key, cam in self.cams.items():
                source = cam.source
                if not getattr(source, "can_close", False):
                    continue
                if key in needed:
                    cam.needed_at = now
                    if source.closed:
                        source.open()
                        log.info("%s: stream opened (needed)", key)
                elif not source.closed and now - cam.needed_at >= STREAM_IDLE_S:
                    source.close()
                    log.info("%s: stream closed (not needed); its snapshot comes from the NVR", key)

    @property
    def decoding(self) -> int:
        """Streams open now (health's ``decoding``)."""
        return sum(1 for cam in self.cams.values() if getattr(cam.source, "decoding", False))

    def _sizes_tick(self, now: float) -> None:
        """A camera whose size was learnt after the inventory (its stream opened late, or the
        NVR's picture told it) goes to Daybook within ``SIZE_NEWS_S``: the zone editor needs it."""
        if not self._inventory_sent:
            return
        if any(
            cam.source.size is not None and cam.source.size != cam.sent_size
            for cam in self.cams.values()
        ):
            self._next["inventory"] = min(self._next["inventory"], now + SIZE_NEWS_S)

    def _snapshot_soon(self, key: str, now: float) -> None:
        cam = self.cams.get(key)
        if cam is not None:
            due = now + SNAPSHOT_SOON_S
            cam.snapshot_due_at = (
                due if cam.snapshot_due_at is None else min(cam.snapshot_due_at, due)
            )

    # --- analysis -------------------------------------------------------------------------

    def tick(self) -> float:
        """Analyse the next camera that is due, if any. Returns a hint of how long to wait."""
        now = self.clock.time()

        def ready(key: str) -> bool:
            frame = self.cams[key].source.latest()
            return frame is not None and frame.seq != self.cams[key].last_seq

        with self.lock:
            key = self.scheduler.next(now, ready)
        if key is not None:
            self._analyse(self.cams[key], now)
        if now >= self._next["housekeeping"]:
            self._next["housekeeping"] = now + 1.0
            self.housekeeping(now)
        return self.scheduler.wait_hint(self.clock.time())

    def analysis_worker(self, name: str = "analysis") -> None:
        """One of ``workers`` analysis threads of a real run. Workers share the scheduler and
        its budget; a camera is never analysed by two of them at once, so its frames stay in
        order. Unlike ``tick`` (tests), a worker never sleeps while something is due."""
        while not self._stop.is_set():
            self.turns.turned(name)
            now = self.clock.time()

            def ready(key: str) -> bool:
                if key in self._busy:
                    return False
                frame = self.cams[key].source.latest()
                return frame is not None and frame.seq != self.cams[key].last_seq

            with self.lock:
                key = self.scheduler.next(now, ready)
                if key is not None:
                    self._busy.add(key)
                hint = self.scheduler.wait_hint(now) if key is None else 0.0
            if key is None:
                self._stop.wait(min(0.05, max(0.002, hint)))
                continue
            try:
                self._analyse(self.cams[key], now)
            except Exception:  # keep the worker alive; the next turn tries again
                log.exception("analysis of %s failed", key)
            finally:
                with self.lock:
                    self._busy.discard(key)

    def housekeeping_tick(self) -> float:
        now = self.clock.time()
        if now >= self._next["housekeeping"]:
            self._next["housekeeping"] = now + 1.0
            self.housekeeping(now)
        return 1.0

    def _analyse(self, cam: Cam, now: float) -> None:
        frame = cam.source.latest()
        if frame is None:
            return
        cam.last_seq = frame.seq
        try:
            detections = cam.detector.detect(frame)
        except Exception as exc:  # a broken model must not stop the other cameras
            cam.error = f"detector error: {type(exc).__name__}"
            log.exception("%s: detector failed", cam.key)
            return
        cam.error = None
        with self.lock:
            result = cam.analyzer.process(detections, frame.t, frame.w, frame.h, frame.image)
            cam.result, cam.frame = result, frame
            cam.analysed.append(now)
            cam.stats.add(result)
            self._count_today(cam, result, now)
            events = cam.incidents.step(frame.t, result.queue, result.wait_s, result.staff)
            if events:
                self._queue_events(cam, events, (frame, result), now)
        self.heat.add(cam.key, (p.foot for p in result.people), frame.t)
        self.hub.notify()

    def _count_today(self, cam: Cam, result: FrameResult, now: float) -> None:
        day = time.localtime(now).tm_yday
        if cam.day != day:
            cam.day, cam.entered_today, cam.exited_today = day, 0, 0
        cam.entered_today += result.entered
        cam.exited_today += result.exited

    def _queue_events(self, cam: Cam, events: list[dict], ctx, now: float) -> None:
        for event in events:
            image = None
            if event["phase"] == "start" and ctx is not None and self.rules.alert_photo:
                frame, result = ctx
                image = alert_photo(
                    frame.image,
                    result,
                    cam.zones,
                    kind=event["kind"],
                    privacy_blur=self.rules.privacy_blur,
                    lang=self.lang,
                )
            if self.client is not None and self.outbox is not None:
                self.outbox.put_event(event, image, created=now)
            self.events_log.appendleft(
                {
                    **{
                        k: event[k]
                        for k in (
                            "kind",
                            "phase",
                            "key",
                            "at",
                            "queue",
                            "wait_s",
                            "staff",
                            "peak_queue",
                            "peak_wait_s",
                        )
                    },
                    "camera": cam.name,
                    "photo": image is not None,
                }
            )
            log.info(
                "%s %s on %s (queue %s, wait %s s, staff %s)",
                event["kind"],
                event["phase"],
                cam.key,
                event["queue"],
                event["wait_s"],
                event["staff"],
            )

    def housekeeping(self, now: float) -> None:
        self.streams_tick(now)
        self._sizes_tick(now)
        with self.lock:
            for cam in self.cams.values():
                rows = cam.stats.close_until(now)
                if rows and self.client is not None and self.outbox is not None:
                    self.outbox.put_stats(rows, created=now)
                stale = cam.incidents.check_stale(now)
                if stale:
                    self._queue_events(cam, stale, None, now)
        if now >= self._next["purge"]:
            self._next["purge"] = now + 3600.0
            if self.outbox is not None:
                dropped = self.outbox.purge(now)
                if dropped:
                    log.warning("dropped %d items older than 7 days", dropped)
            if self.recorder is not None:
                self.recorder.prune()

    # --- recording ------------------------------------------------------------------------

    def record_tick(self) -> float:
        recorder = self.recorder
        if recorder is None or not recorder.wanted:
            return 0.5
        now = self.clock.time()
        period = 1.0 / recorder.fps
        for key in sorted(recorder.wanted):
            cam = self.cams.get(key)
            if cam is None or now < cam.next_record_at:
                continue
            late = now - cam.next_record_at
            cam.next_record_at = (cam.next_record_at if late < period else now) + period
            frame = cam.source.latest()
            if frame is None or now - frame.t > 5.0:
                continue
            recorder.push(key, apply_masks(frame.image, cam.zones), now)
        return period

    # --- the network ----------------------------------------------------------------------

    def net_tick(self) -> float:
        """Talk to Daybook: the three lanes once each, in order (§14.8). A real run gives each lane
        a thread of its own (``start``); tests drive them together with a ``FakeClock``."""
        if self.client is None:
            return 1.0
        return min(self.control_tick(), self.pictures_tick(), self.bulk_tick())

    def control_tick(self) -> float:
        """``cameras/``, ``config/``, ``live/``, ``jobs/`` and starting or stopping the video."""
        return self._lane("control", self._control)

    def pictures_tick(self) -> float:
        """``frames/`` of the watched cameras (and the boxes over a live video)."""
        return self._lane("pictures", self._pictures)

    def bulk_tick(self) -> float:
        """Snapshots (with the NVR's picture), ``events/`` and ``stats/``."""
        return self._lane("bulk", self._bulk)

    def _lane(self, name: str, work: Callable[[float], float]) -> float:
        if self.client is None:
            return 1.0
        lane = self.lanes[name]
        now = self.clock.time()
        if now < lane.offline_until:  # an OfflineError pauses only its own lane
            return min(1.0, lane.offline_until - now)
        try:
            wait = work(now)
            lane.state, lane.error, lane.last_ok = "ok", None, self.clock.time()
        except RevokedError as exc:
            lane.state = "not_paired" if exc.code == "not_paired" else "revoked"
            lane.error = exc.detail or exc.code
            wait = 1.0
        except OfflineError as exc:
            lane.state, lane.error = "offline", exc.detail or exc.code
            lane.offline_until = self.clock.time() + OFFLINE_PAUSE_S
            wait = 1.0
        except DaybookError as exc:
            lane.state, lane.error = "error", str(exc)
            log.warning("Daybook said %s (%s lane)", exc, name)
            wait = 0.5
        if name == "control":
            self.net_state, self.net_error = lane.state, lane.error
        return wait

    def _control(self, now: float) -> float:
        due = self._need_inventory or now >= self._next["inventory"]
        if due and not self._send_inventory(now):
            return 0.5
        if self._need_config or now >= self._next["config"]:
            self._fetch_config(now)
        if now >= self._next["live"]:
            self._send_live(now)
            if self._need_config:
                self._fetch_config(now)
        if self.jobs_flag:
            self._fetch_jobs(now)
        self._update_video(now)
        if self._stopper is not None:  # a push that stops waits for its ffmpeg: never here
            with self.lock:
                pushes = pushes_in(self.video)
            self._stopper.adopt_all(pushes)
        return max(0.05, min(0.5, self._next["live"] - self.clock.time()))

    def _pictures(self, now: float) -> float:
        if not self._inventory_sent:
            return 0.5
        self._send_frames(now)
        with self.lock:
            busy = bool(self.watch or self.video)
        return 0.1 if busy else 0.5

    def _bulk(self, now: float) -> float:
        if not self._inventory_sent:
            return 0.5
        self._send_snapshots(now)
        self._flush_events(now)
        if now >= self._next["stats"]:
            self._flush_stats(now)
        return 0.5

    def _send_inventory(self, now: float) -> bool:
        if (
            self._need_inventory
            and now - self.started_at < 15.0
            and any(cam.source.latest() is None for cam in self.cams.values())
        ):
            return False  # wait a moment for the cameras to give their size
        described = [cam.source.describe() for cam in self.cams.values()]
        reply = self.client.cameras(described)
        for cam, line in zip(self.cams.values(), described, strict=True):
            cam.sent_size = (line["w"], line["h"]) if line.get("w") and line.get("h") else None
        with self.lock:
            for item in reply.get("cameras") or []:
                cam = self.cams.get(item.get("key"))
                if cam is not None and item.get("id") is not None:
                    cam.cfg.id = item["id"]
        self._need_inventory = False
        self._inventory_sent = True
        self._next["inventory"] = now + INVENTORY_EVERY_S
        return True

    def _fetch_config(self, now: float) -> None:
        self.apply_config(self.client.config())
        self._need_config = False
        self._next["config"] = now + CONFIG_EVERY_S

    def _live_payload(self, now: float) -> dict:
        self._cpu_value = self.cpu.sample()
        cameras, total_fps = [], 0.0
        with self.lock:
            for cam in self.cams.values():
                result = cam.fresh_result(now) if cam.cfg.enabled else None
                fps = cam.fps(now) if cam.cfg.enabled else 0.0
                total_fps += fps
                cameras.append(
                    {
                        "key": cam.key,
                        "online": cam.source.online,
                        "fps": fps,
                        "people": result.people_count if result else 0,
                        "queue": result.queue if result else 0,
                        "staff": result.staff if result else 0,
                        "wait_s": result.wait_s if result else 0,
                        "error": cam.error or cam.source.error,
                        **self._video_report(cam.key),
                    }
                )
        return {
            "at": iso(now),
            "agent": {
                "version": __version__,
                "fps": round(total_fps, 1),
                "cpu": self._cpu_value,
                "video": self.can_video,
                **({"video_v": VIDEO_V} if self.can_video else {}),
            },
            "cameras": cameras,
        }

    @property
    def can_video(self) -> bool:
        """This box can publish live video (§13.3): ffmpeg with SRT and a working encoder."""
        return bool(self.ffmpeg and self.video_encoder)

    def _send_live(self, now: float) -> None:
        reply = self.client.live(self._with_health(self._live_payload(now)))
        self.counters["lives_sent"] += 1
        asked = {}
        for item in reply.get("video") or []:
            if not isinstance(item, dict) or item.get("key") not in self.cams:
                continue
            url = str(item.get("url") or "")
            q = item.get("q") or "hd"  # a 0.10.0 server names no quality: hd
            if url.startswith("srt://") and self.can_video and q in QUALITIES:
                asked[(item["key"], q)] = url
        with self.lock:
            self.watch = {k for k in reply.get("watch") or [] if k in self.cams}
            for key, url in asked.items():
                self.video_asked[key] = (url, now)
            busy = bool(self.watch or self.video_asked)
        self._next["live"] = now + (LIVE_WATCHED_S if busy else LIVE_EVERY_S)
        version = reply.get("config_version")
        if version and version != self.config_version:
            self._need_config = True
        if (reply.get("jobs") or 0) > 0:
            self.jobs_flag = True
        if reply.get("server_time"):
            try:
                self.server_skew_s = round(parse_iso(reply["server_time"]) - now, 1)
                if abs(self.server_skew_s) > 120:
                    log.warning("this PC's clock is %+.0f s off Daybook's", -self.server_skew_s)
            except ValueError:
                pass
        self._after_live(reply, now)

    def health(self) -> dict:
        """``agent.health`` (§14.5): the supervisor's word, this PC, the plan, the cameras."""
        with self.lock:
            analysed = sum(1 for cam in self.cams.values() if cam.cfg.enabled)
            cameras = len(self.cams)
        return health_payload(
            self.supervision,
            hardware=self.hardware,
            budget=self.scheduler.max_per_s,
            analysed=analysed,
            decoding=self.decoding,
            cameras=cameras,
        )

    def _with_health(self, payload: dict) -> dict:
        health = self.health()
        self._health_sent = health["paused"]
        payload.setdefault("agent", {})["health"] = health
        return payload

    def _after_live(self, reply: dict, now: float) -> None:
        """``fast`` (§5.5): the branch's live page is open, so ``live/`` every second. A camera
        just asked for (watched, or as video) opens its stream at once (§14.7). The pauses this
        live/ carried got their 200: they are dropped (§14.4)."""
        sent, self._health_sent = self._health_sent, []
        self.supervision.sent(sent)
        self.fast = bool(reply.get("fast"))
        if self.fast:
            self._next["live"] = min(self._next["live"], now + LIVE_WATCHED_S)
        self.streams_tick(now)

    def _fetch_jobs(self, now: float) -> None:
        jobs = self.client.jobs()
        self.jobs_flag = False
        with self.lock:
            for clip in jobs.get("clips") or []:
                try:
                    self.pending_clips[int(clip["id"])] = {
                        "key": clip["key"],
                        "start": parse_iso(clip["start"]),
                        "end": parse_iso(clip["end"]),
                        "received_at": now,
                    }
                except (KeyError, TypeError, ValueError):
                    log.warning("ignoring a malformed clip job: %r", clip)
            for key in jobs.get("snapshots") or []:
                self._snapshot_soon(key, now)

    # --- live video (§13) -----------------------------------------------------------------

    def _update_video(self, now: float) -> None:
        """Publish every camera and quality Daybook asks for as video (§13.3): start what is new,
        keep every address fresh, and stop a quality ``STOP_AFTER_S`` after its last ask. Never
        waits for ffmpeg (the control lane calls this): pushes start and end on their threads."""
        with self.lock:
            for asked, (_url, at) in list(self.video_asked.items()):
                if now - at > STOP_AFTER_S:
                    del self.video_asked[asked]
            wanted: dict[str, dict[str, str]] = {}
            if self.can_video:
                for asked, (url, _at) in self.video_asked.items():
                    key, q = asked if isinstance(asked, tuple) else (asked, "hd")
                    wanted.setdefault(key, {})[q] = url
            stopping = [self.video.pop(key) for key in list(self.video) if key not in wanted]
            started = False
            for key, urls in wanted.items():
                video = self.video.get(key)
                if video is None:
                    video = CameraVideo(
                        key,
                        self.ffmpeg or "",
                        self.video_encoder or "",
                        lambda quality, key=key: self._video_picture(key, quality),
                    )
                    self.video[key] = video
                    started = True
                video.ask(urls)
            if stopping or started:
                self._apply_rules()
        for video in stopping:
            video.stop()  # never waits (the lanes' Stopper may run it on a thread of its own)
            log.info("%s: live video stopped", video.key)

    def _video_picture(self, key: str, quality: Quality | str = "hd"):
        """The camera's latest picture as its video shows it in ``quality`` (§13.3): at most
        that wide, masked, heads blurred under ``privacy_blur`` and the people's boxes drawn in
        where they are in this very picture; None when it has none fresh."""
        if isinstance(quality, str):
            quality = QUALITIES[quality]
        cam, video = self.cams.get(key), self.video.get(key)
        if cam is None or video is None:
            return None
        frame = cam.source.latest()
        now = self.clock.time()
        if frame is None or now - frame.t > STALE_S:
            return None
        with self.lock:
            result = cam.fresh_result(now) if cam.cfg.enabled else None
            analysed = cam.frame if result is not None else None
            zones, rules = cam.zones, self.rules
        return video.scene.picture(quality, frame, analysed, result, zones, rules, now)

    def _video_report(self, key: str) -> dict:
        """§5.5 ``cameras[].video``: the state of each quality published, absent when none."""
        video = self.video.get(key)
        states = video.states() if video is not None else {}
        return {"video": states} if states else {}

    def _send_boxes(self, now: float) -> None:
        """The boxes of a live video sent apart from it (§5.6 ``meta`` without ``image``) come
        only from a box that draws nothing into its video (0.3). This one draws them into the
        very pictures (``video_v`` 2, §13.3) and sends none: boxes sent apart trail behind the
        people, and a dashboard drawing them as well would show every box twice."""

    def _send_frames(self, now: float) -> None:
        self._send_boxes(now)
        with self.lock:
            watched = sorted(self.watch)
        period = 1.0 / max(0.5, self.rules.live_fps)
        for key in watched:
            cam = self.cams[key]
            if now - cam.last_frame_sent_at < period - 1e-6:
                continue
            with self.lock:
                if cam.cfg.enabled:
                    frame, result = cam.frame, cam.result
                    if frame is None or result is None or frame.seq == cam.frame_sent_seq:
                        continue
                    people = list(result.people)
                else:
                    frame, people = cam.source.latest(), []
                    if frame is None or frame.seq == cam.frame_sent_seq:
                        continue
                zones = cam.zones
                blur = self.rules.privacy_blur
            if self.clock.time() - frame.t > FRAME_MAX_AGE_S:
                continue  # too old to show live: the next one goes instead
            jpeg, w, h = self._jpeg(
                outgoing(frame.image, zones, people, privacy_blur=blur),
                FRAME_MAX_BYTES,
                FRAME_MAX_WIDTH,
            )
            meta = {"at": iso_ms(frame.t), "w": w, "h": h, "people": [p.to_meta() for p in people]}
            self.client.frame(key, jpeg, meta)
            cam.last_frame_sent_at = now
            cam.frame_sent_seq = frame.seq
            self.counters["frames_sent"] += 1

    @staticmethod
    def _jpeg(image, max_bytes: int, max_width: int) -> tuple[bytes, int, int]:
        h, w = image.shape[:2]
        if w > max_width:
            h, w = round(h * max_width / w), max_width
        data = encode_jpeg(image, max_bytes=max_bytes, max_width=max_width, quality=80)
        return data, w, h

    def _snapshot_jpeg(self, cam: Cam) -> bytes | None:
        if cam.source.kind == "nvr" and self.nvr_snapshot is not None:
            try:
                data = self.nvr_snapshot(cam)
            except Exception as exc:  # fall back to the stream
                log.warning("%s: NVR snapshot failed: %s", cam.key, exc)
                data = None
            if data:
                import cv2
                import numpy as np

                image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                if image is not None:
                    cam.source.saw_picture(int(image.shape[1]), int(image.shape[0]))
                    return encode_jpeg(
                        apply_masks(image, cam.zones),
                        max_bytes=SNAPSHOT_MAX_BYTES,
                        max_width=1920,
                        quality=88,
                    )
        frame = cam.source.latest()
        if frame is None:
            if cam.source.kind == "nvr" and self.nvr_snapshot is not None:
                cam.source.missed_picture()
            return None
        return encode_jpeg(
            apply_masks(frame.image, cam.zones),
            max_bytes=SNAPSHOT_MAX_BYTES,
            max_width=1920,
            quality=88,
        )

    def _send_snapshots(self, now: float) -> None:
        for cam in list(self.cams.values()):
            with self.lock:  # the control lane may ask for one meanwhile (config/, jobs/)
                due = cam.snapshot_due_at
            if due is None or now < due:
                continue
            jpeg = self._snapshot_jpeg(cam)
            self.turns.turned("bulk")  # each picture is a request to the NVR: still turning
            if jpeg is None:
                wait = min(SNAPSHOT_RETRY_S, SNAPSHOT_SOON_S * 2**cam.snapshot_misses)
                cam.snapshot_misses += 1
                self._snapshot_next(cam, due, now + wait)
                continue
            cam.snapshot_misses = 0
            cam.snapshot_jpeg = jpeg  # what a closed camera's tile shows on the status page
            self.client.snapshot(cam.key, jpeg)
            self.turns.turned("bulk")
            cam.last_snapshot_at = now
            self._snapshot_next(cam, due, now + SNAPSHOT_EVERY_S)
            self.counters["snapshots_sent"] += 1

    def _snapshot_next(self, cam: Cam, was: float, then: float) -> None:
        """The next snapshot at ``then``, unless one was asked for while this one was made."""
        with self.lock:
            if cam.snapshot_due_at == was:
                cam.snapshot_due_at = then

    def _flush_events(self, now: float) -> None:
        if self.outbox is None:
            return
        for item_id, event, image in self.outbox.peek("event", 50):
            try:
                self.client.event(event, image)
            except (OfflineError, RevokedError):
                raise
            except DaybookError as exc:
                log.warning(
                    "Daybook refused event %s (%s); dropping it", event.get("event_id"), exc
                )
            self.outbox.delete([item_id])
            self.counters["events_sent"] += 1
            self.turns.turned("bulk")

    def _flush_stats(self, now: float) -> None:
        self._next["stats"] = now + STATS_FLUSH_EVERY_S
        if self.outbox is None:
            return
        while True:
            items = self.outbox.peek("stats", 2000)
            if not items:
                return
            try:
                reply = self.client.stats([body for _id, body, _blob in items])
            except (OfflineError, RevokedError):
                raise
            except DaybookError as exc:
                log.warning("Daybook refused %d stat rows (%s); dropping them", len(items), exc)
                reply = {}
            if reply.get("skipped"):
                log.info("Daybook skipped %d stat rows", len(reply["skipped"]))
            self.outbox.delete([item_id for item_id, _body, _blob in items])
            self.counters["minutes_sent"] += len(items)
            if len(items) < 2000:
                return

    # --- clip jobs ------------------------------------------------------------------------

    def clip_tick(self) -> int:
        """Answer the clip jobs whose window has passed. Returns how many were answered."""
        if self.client is None:
            return 0
        now = self.clock.time()
        with self.lock:
            due = [
                (cid, job)
                for cid, job in sorted(self.pending_clips.items())
                if now >= job["end"] + CLIP_GRACE_S
            ]
            for cid, _job in due:
                del self.pending_clips[cid]
        answered = 0
        for cid, job in due:
            try:
                clip = self._make_clip(job)
            except ClipError as exc:
                try:
                    self.client.clip_failed(cid, exc.reason, exc.detail)
                    self.counters["clips_failed"] += 1
                    answered += 1
                except DaybookError as send_exc:
                    log.warning("cannot report clip %s: %s", cid, send_exc)
                continue
            try:
                self.client.clip(cid, clip.video, clip.poster, clip.meta)
                self.counters["clips_sent"] += 1
                answered += 1
                self.events_log.appendleft(
                    {
                        "kind": "clip",
                        "phase": "ready",
                        "key": job["key"],
                        "at": iso(now),
                        "camera": self.cams[job["key"]].name,
                        "duration_s": clip.meta["duration_s"],
                    }
                )
            except DaybookError as exc:  # Daybook offers it again after 5 minutes
                log.warning("cannot upload clip %s: %s", cid, exc)
        return answered

    def _make_clip(self, job: dict) -> Clip:
        cam = self.cams.get(job["key"])
        if cam is None:
            raise ClipError("camera_offline", "this box has no such camera")
        start, end = job["start"], job["end"]
        recorder_error: ClipError | None = None
        if self.recorder is not None and self.recorder.available:
            try:
                return self.recorder.cut(cam.key, start, end)
            except ClipError as exc:
                recorder_error = exc
        if cam.source.kind == "nvr" and self.nvr_clip is not None:
            try:
                return self.nvr_clip(cam, start, end)
            except ClipError:
                raise
            except Exception as exc:
                raise ClipError("nvr_error", str(exc)[:200]) from exc
        if recorder_error is not None and recorder_error.reason == "too_old":
            raise recorder_error
        if not cam.source.online:
            raise ClipError("camera_offline", "the camera is offline")
        raise recorder_error or ClipError("not_recorded", "this camera is not recorded")

    # --- what the status page shows -------------------------------------------------------

    def status(self) -> dict:
        now = self.clock.time()
        with self.lock:
            cameras = []
            for cam in self.cams.values():
                result = cam.fresh_result(now) if cam.cfg.enabled else None
                size = cam.source.size
                cameras.append(
                    {
                        "key": cam.key,
                        "name": cam.name,
                        "source": cam.source.kind,
                        "role": cam.cfg.role,
                        "enabled": cam.cfg.enabled,
                        "online": cam.source.online,
                        "fps": cam.fps(now),
                        "fps_in": cam.source.fps_in,
                        "w": size[0] if size else None,
                        "h": size[1] if size else None,
                        "people": result.people_count if result else None,
                        "queue": result.queue if result else None,
                        "staff": result.staff if result else None,
                        "wait_s": result.wait_s if result else None,
                        "entered_today": cam.entered_today,
                        "exited_today": cam.exited_today,
                        "zones": len(cam.zones.all),
                        "watched": cam.key in self.watch,
                        "video": self.video[cam.key].status() if cam.key in self.video else None,
                        "precise": cam.key in self.precise,
                        "closed": cam.source.closed,
                        "recording": bool(self.recorder and cam.key in self.recorder.wanted),
                        "error": cam.error or cam.source.error,
                        "open": cam.incidents.open_incidents(),
                    }
                )
            open_count = sum(len(c["open"]) for c in cameras)
            entrance = [c for c in cameras if c["role"] == "entrance"]
            totals = {
                "entered_today": sum(c["entered_today"] for c in (entrance or cameras)),
                "queue": sum(c["queue"] or 0 for c in cameras if c["role"] == "counter"),
                "staff": sum(c["staff"] or 0 for c in cameras if c["role"] == "counter"),
                "wait_s": max([c["wait_s"] or 0 for c in cameras] or [0]),
                "open": open_count,
            }
            client = self.client
            return {
                "version": __version__,
                "now": iso(now),
                "uptime_s": int(now - self.started_at),
                "lang": self.lang,
                "agent": self.agent_info,
                "server": {
                    "state": self.net_state,
                    "url": client.base_url if client else None,
                    "error": self.net_error,
                    "last_ok": iso(client.last_ok_at) if client and client.last_ok_at else None,
                    "queued": {
                        "stats": self.outbox.count("stats") if self.outbox else 0,
                        "events": self.outbox.count("event") if self.outbox else 0,
                    },
                    "counters": dict(self.counters),
                    "lanes": {name: lane.as_json() for name, lane in self.lanes.items()},
                    "fast": self.fast,
                },
                "detector": self.detector_name,
                "precise_detector": _name_of(self.precise_detector),
                "encoder": self.encoder,
                "cpu": self._cpu_now(now),
                "rules": asdict(self.rules),
                "health": self.health(),
                "cameras": cameras,
                "totals": totals,
                "events": list(self.events_log)[:12],
            }

    def _cpu_now(self, now: float) -> int:
        """The live report samples the CPU every 5 s; without a server, the page does."""
        if self.client is None and now - self._cpu_at >= 5.0:
            self._cpu_at = now
            self._cpu_value = self.cpu.sample()
        return self._cpu_value

    # --- the same-PC live view (§12) -------------------------------------------------------

    def live_state(self, key: str, *, predict: bool = False) -> LiveState | None:
        """A camera's picture for a same-PC stream: the analysed frame with its people when the
        camera is analysed and fresh, else its latest picture (``analysed: false``).

        ``predict``: when the camera has a newer picture than its last analysed one (at most
        ``PREDICT_MAX_S`` later), that picture with every box moved along its track's velocity
        (``predicted: true``), so the wall plays at the stream's rate between analyses."""
        cam = self.cams.get(key)
        if cam is None:
            return None
        now = self.clock.time()
        with self.lock:
            result = cam.fresh_result(now) if cam.cfg.enabled else None
            frame = cam.frame if result is not None else None
            analysed = frame is not None
            if not analysed:
                frame = cam.source.latest()
            if frame is None:
                return None
            people = list(result.people) if analysed and result is not None else []
            predicted = False
            if predict and analysed and result is not None:
                latest = cam.source.latest()
                gap = latest.t - result.t if latest is not None else 0.0
                if latest is not None and latest.seq > frame.seq and 0 < gap <= PREDICT_MAX_S:
                    frame, predicted = latest, True
                    people = [_moved(p, min(gap, PREDICT_SHIFT_S), gap) for p in people]
            meta = {
                "key": key,
                "seq": frame.seq,
                "at": iso_ms(frame.t),
                "analysed": analysed,
                "fps": cam.fps(now) if cam.cfg.enabled else 0.0,
                "queue": result.queue if analysed and result is not None else 0,
                "staff": result.staff if analysed and result is not None else 0,
                "entered_today": cam.entered_today,
                "exited_today": cam.exited_today,
                "people": [p.to_meta(local=True) for p in people],
            }
            if predicted:
                meta["predicted"] = True
            return LiveState(
                seq=frame.seq,
                image=frame.image,
                analysed=analysed,
                meta=meta,
                people=people,
                zones=cam.zones,
                blur=self.rules.privacy_blur,
                predicted=predicted,
            )

    def hello(self) -> dict:
        """§12.1: who this box is and which cameras it has."""
        now = self.clock.time()
        with self.lock:
            info = self.agent_info if self.client is not None else None
            cameras = []
            for cam in self.cams.values():
                size = cam.source.size
                cameras.append(
                    {
                        "key": cam.key,
                        "name": cam.name,
                        "online": cam.source.online,
                        "enabled": cam.cfg.enabled,
                        "w": size[0] if size else None,
                        "h": size[1] if size else None,
                        "fps": cam.fps(now) if cam.cfg.enabled else 0.0,
                    }
                )
        agent = None
        if info and info.get("id") is not None:
            branch = info.get("branch") or None
            agent = {
                "id": info.get("id"),
                "name": info.get("name"),
                "branch": {"id": branch.get("id"), "name": branch.get("name")} if branch else None,
            }
        return {
            "version": __version__,
            "agent": agent,
            "server": self.client.base_url if self.client is not None else None,
            "detector": self.detector_name,
            "device": self.device,
            "max_fps": self.max_live_fps,
            "cameras": cameras,
        }

    def heatmap(self, key: str) -> dict | None:
        if key not in self.cams:
            return None
        return self.heat.get(key, self.clock.time())

    def still_of(self, key: str) -> bytes | None:
        """A closed camera's last snapshot (masked), shown on the status page instead of opening
        its stream (§14.7); None for a camera whose stream is open."""
        cam = self.cams.get(key)
        if cam is None or not cam.source.closed:
            return None
        return cam.snapshot_jpeg

    def preview_jpeg(self, key: str, *, max_width: int = 960) -> bytes | None:
        cam = self.cams.get(key)
        if cam is None:
            return None
        frame = cam.source.latest()
        if frame is None:
            return self.still_of(key)
        with self.lock:
            result = cam.fresh_result(self.clock.time()) if cam.cfg.enabled else None
            zones = cam.zones
            blur = self.rules.privacy_blur
        shift = min(1.0, max(0.0, frame.t - result.t)) if result is not None else 0.0
        image = preview(
            frame.image, result, zones, privacy_blur=blur, lang=self.lang, shift_s=shift
        )
        return encode_jpeg(image, max_bytes=700_000, max_width=max_width, quality=82)

    # --- running for real -----------------------------------------------------------------

    def start(self) -> None:
        # Every stream opens at the start (its size and state for the inventory); the ones
        # nobody needs close STREAM_IDLE_S later (§14.7). They open one after another, 150 ms
        # apart: 24 RTSP openings (each probes its stream) at once are a CPU spike for this PC
        # and a burst for the NVR.
        for cam in self.cams.values():
            cam.needed_at = self.clock.time()
        captures = 0
        for cam in self.cams.values():
            if cam.source.kind in ("nvr", "rtsp", "file") and captures:
                self._stop.wait(START_STAGGER_S)
            captures += cam.source.kind in ("nvr", "rtsp", "file")
            cam.source.start()
        self._stopper = Stopper()
        for _index in range(self.workers):
            self._start_analysis_worker()
        loops = [
            ("housekeeping", self.housekeeping_tick, 1.0),
            ("recorder", self.record_tick, 0.5),
            ("clips", self.clip_tick, 1.0),
        ]
        if self.client is not None:  # §14.8: each lane on a thread of its own
            loops[2:2] = [
                ("control", self.control_tick, 1.0),
                ("pictures", self.pictures_tick, 0.5),
                ("bulk", self.bulk_tick, 1.0),
            ]
        for name, step, cap in loops:
            thread = threading.Thread(
                target=self._loop, args=(name, step, cap), name=f"koz-{name}", daemon=True
            )
            thread.start()
            self._threads.append(thread)

    def _start_analysis_worker(self) -> None:
        name = f"analysis-{sum(t.name.startswith('koz-analysis-') for t in self._threads)}"
        thread = threading.Thread(
            target=self.analysis_worker, args=(name,), name=f"koz-{name}", daemon=True
        )
        thread.start()
        self._threads.append(thread)

    # Loops whose turns the heartbeat watches (§14.1): a clip may take minutes, so not ``clips``.
    WATCHED_LOOPS = ("housekeeping", "recorder", "control", "pictures", "bulk")

    def loop_turns(self) -> dict[str, float]:
        """When each watched loop of a real run last turned (``time.monotonic``)."""
        turns = self.turns.snapshot()
        return {
            name: at
            for name, at in turns.items()
            if name in self.WATCHED_LOOPS or name.startswith("analysis-")
        }

    def _loop(self, name: str, step: Callable[[], float | int | None], cap: float) -> None:
        while not self._stop.is_set():
            self.turns.turned(name)
            try:
                wait = step()
            except Exception:  # keep the service up; the next turn tries again
                log.exception("the %s loop failed", name)
                wait = 2.0
            if not isinstance(wait, float):
                wait = cap
            self._stop.wait(min(cap, max(0.01, wait)))

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=10)
        self._threads.clear()
        with self.lock:
            pushes = list(self.video.values())
            self.video.clear()
        for push in pushes:
            push.stop()
        if self._stopper is not None:
            self._stopper.join(timeout=10)
        for cam in self.cams.values():
            cam.source.stop()
        if self.recorder is not None:
            self.recorder.close()


def _camera_keys(mapping) -> set[str]:
    """The camera keys of a map keyed by camera (or by camera and quality)."""
    return {key if isinstance(key, str) else str(key[0]) for key in mapping}


def _name_of(detector) -> str | None:
    """A detector's name for the status page (``yolox-s``), None without one."""
    if detector is None:
        return None
    return getattr(detector, "full_name", None) or getattr(detector, "name", None)
