"""``koz-agent``: the command line of the Ko‘z box (contract §10).

koz-agent                                              # no arguments: set up what is missing, run
koz-agent setup                                        # pair, the NVR, start with Windows: asked
koz-agent pair https://daybook.example KOZ-7F3K-92QD   # once, stores the token locally
koz-agent nvr set 192.168.0.250                        # asks for the NVR user and password
koz-agent sources                                      # NVR channels, RTSP sources, scenes
koz-agent run                                          # the box (supervised, §14); page on :8737
koz-agent run --scene rush                             # the generated scene, no cameras needed
koz-agent status | stop | restart                      # the running box (§14.1)
koz-agent selftest                                     # model, speed, server reachability
koz-agent speed                                        # this PC and the detector run chooses
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import logging
import os
import platform
import socket
import sys
import threading
import time
from pathlib import Path

from . import __version__
from .clock import SystemClock
from .paths import data_dir

log = logging.getLogger("koz_agent")


def _paths() -> dict[str, Path]:
    root = data_dir()
    return {
        "root": root,
        "settings": root / "agent.json",
        "config": root / "config.json",
        "outbox": root / "outbox.sqlite3",
        "recordings": root / "recordings",
        "logs": root / "logs",
    }


def _store():
    from .secretstore import SecretStore

    return SecretStore(data_dir())


def _host_info() -> dict:
    system = platform.system()
    release = platform.release()
    if system == "Windows":
        try:
            build = int(platform.version().split(".")[-1])
            release = "11" if build >= 22000 else release
        except ValueError:
            pass
    return {
        "hostname": socket.gethostname(),
        "os": f"{system} {release}".strip(),
        "version": __version__,
    }


def _print(text: str = "", end: str = "\n") -> None:
    """Print, never failing: an old console code page gets ASCII, and a program without a console
    (koz-box.exe in the background) prints nowhere rather than stopping."""
    try:
        print(text, end=end, flush=True)
    except UnicodeEncodeError:
        with contextlib.suppress(OSError, ValueError, AttributeError):
            print(text.encode("ascii", "replace").decode(), end=end, flush=True)
    except (OSError, ValueError, AttributeError):
        pass


# --- pair ---------------------------------------------------------------------------------


def pair_box(server: str, code: str) -> dict:
    """Pairs this PC with Daybook (§5.1) and keeps the token; Daybook's ``agent``. Raises
    ``DaybookError`` (``bad_code``, ``OfflineError``, ``no_token``)."""
    from .client import DaybookClient, DaybookError
    from .settings import Settings

    paths = _paths()
    server = server.rstrip("/")
    if not server.startswith(("https://", "http://")):
        server = "https://" + server
    client = DaybookClient(server)
    try:
        reply = client.pair(code.strip().upper(), _host_info())
    finally:
        client.close()
    token = reply.get("token")
    if not token:
        raise DaybookError(200, "no_token", "Daybook did not return a token")
    _store().set("token", token)
    settings = Settings.load(paths["settings"])
    settings.server = server
    settings.agent = reply.get("agent")
    settings.save(paths["settings"])
    paths["config"].unlink(missing_ok=True)
    return reply.get("agent") or {}


def cmd_pair(args) -> int:
    from .client import DaybookError

    try:
        agent = pair_box(args.server, args.code)
    except DaybookError as exc:
        if exc.code == "bad_code":
            _print("This pairing code is unknown, used or expired. Create a new one in Daybook.")
        elif exc.code == "no_token":
            _print("Daybook did not return a token.")
        else:
            _print(f"Pairing failed: {exc}")
        return 2
    company = (agent.get("company") or {}).get("name", "")
    branch = (agent.get("branch") or {}).get("name", "")
    _print(f"Paired: {agent.get('name', 'Ko‘z box')} · {branch} ({company})")
    _print("Next: `koz-agent nvr set <host>` if the cameras are on an NVR, then `koz-agent run`.")
    return 0


# --- nvr ----------------------------------------------------------------------------------


def cmd_nvr(args) -> int:
    from .nvr import NvrAuthError, NvrClient, NvrError, parse_channel_list, parse_offset
    from .settings import NvrSettings, Settings

    paths = _paths()
    settings = Settings.load(paths["settings"])
    store = _store()
    if args.nvr_cmd == "list":
        if not settings.nvrs:
            _print("No NVR yet. Add one with `koz-agent nvr set <host>`.")
        for nvr in settings.nvrs:
            state = "wrong login — run `nvr set` again" if nvr.auth_failed_at else "ok"
            kind = "main stream" if nvr.stream == 1 else "sub-stream"
            listed = "typed" if nvr.manual_channels else "from the NVR"
            _print(
                f"{nvr.host}:{nvr.port} (RTSP {nvr.rtsp_port})  user {nvr.user}  time {nvr.time}  "
                f"{len(nvr.channels)} channels {listed}, {kind}  {state}"
            )
        return 0
    if args.nvr_cmd == "record":
        return _nvr_record(args, settings, store)
    if args.nvr_cmd == "remove":
        settings.nvrs = [n for n in settings.nvrs if n.host != args.host]
        settings.save(paths["settings"])
        store.delete(f"nvr:{args.host}:password")
        _print(f"Removed {args.host}.")
        return 0

    # nvr set: the user types the login; it is tried once, never guessed or repeated
    if args.time != "auto":
        try:
            parse_offset(args.time)
        except ValueError:
            _print("--time is auto, utc or an offset such as +05:00")
            return 2
    typed: list[int] | None = None
    if args.channels:
        try:
            typed = parse_channel_list(args.channels)
        except ValueError as exc:
            _print(f"--channels: {exc}")
            return 2
    default_user = settings.nvr(args.host).user if settings.nvr(args.host) else "admin"
    user = args.user or input(f"NVR user [{default_user}]: ").strip() or default_user
    # the first-run setup asks for it itself; never a command-line option (it would be seen)
    password = getattr(args, "password", None) or getpass.getpass("NVR password (not shown): ")
    if not password:
        _print("No password given; nothing changed.")
        return 2
    nvr = settings.nvr(args.host) or NvrSettings(host=args.host)
    nvr.port, nvr.user, nvr.time = args.port, user, args.time
    nvr.rtsp_port = args.rtsp_port or 554
    nvr.stream = 1 if args.stream == "main" else 2
    client = NvrClient(args.host, user, password, port=args.port)
    wrong = "Wrong NVR login: the NVR refused this user and password. Nothing was saved."
    careful = "Hikvision locks an account after a few wrong logins, so check it before retrying."
    try:
        channels = client.channels()
    except NvrAuthError:
        _print(wrong)
        _print(careful)
        client.close()
        return 2
    except NvrError as exc:
        channels = None
        checked = False
        if typed is not None:  # no channel list here: the login can still be checked once
            try:
                client.time()
                checked = True
            except NvrAuthError:
                _print(wrong)
                _print(careful)
                client.close()
                return 2
            except NvrError:
                pass
        if checked:
            _print(f"Login OK. The NVR did not list its channels ({exc}); using --channels.")
        else:
            _print(
                f"Could not check the login now ({exc}). Saved anyway; the agent will try when "
                "it runs."
            )
    if args.rtsp_port is None and channels is not None:
        try:
            found = client.rtsp_port()
        except NvrError:
            found = None
        if found:
            nvr.rtsp_port = found
        _print(f"RTSP port {nvr.rtsp_port} ({'from the NVR' if found else 'the default'})")
    client.close()
    if typed is not None:
        names = {c.id: c.name for c in channels or []}
        nvr.channels = [{"id": n, "name": names.get(n) or f"Kamera {n}"} for n in typed]
        nvr.manual_channels = True
        _print(f"{len(typed)} channels as typed: {args.channels}")
    elif channels is not None:
        nvr.channels = [{"id": c.id, "name": c.name} for c in channels]
        nvr.manual_channels = False
        _print(
            f"Login OK. {len(channels)} channels: "
            + ", ".join(f"{c.id} {c.name}" for c in channels[:12])
            + (" …" if len(channels) > 12 else "")
        )
    nvr.auth_failed_at = None
    if settings.nvr(args.host) is None:
        settings.nvrs.append(nvr)
    store.set(nvr.secret_name, password)
    settings.save(paths["settings"])
    return 0


# --- sources ------------------------------------------------------------------------------


def cmd_sources(args) -> int:
    from .scene import CAMERAS, SCENES, suggest_zones
    from .settings import Settings, SourceSettings
    from .sources import KEY, slug

    paths = _paths()
    settings = Settings.load(paths["settings"])
    if args.suggest_zones:
        _print(zones_json(suggest_zones(args.sim_cameras)))
        return 0
    if args.src_cmd == "add":
        key = f"{args.kind}:{slug(args.name)}"
        if not KEY.match(key) or any(s.key == key for s in settings.sources):
            _print(f"{key} is taken or not a valid camera key.")
            return 2
        source = SourceSettings(key=key, kind=args.kind, name=args.name)
        if args.kind == "rtsp":
            _store().set(source.secret_name, args.target)
        else:
            source.target = args.target
        settings.sources.append(source)
        settings.save(paths["settings"])
        _print(f"Added {key}.")
        return 0
    if args.src_cmd == "remove":
        settings.sources = [s for s in settings.sources if s.key != args.key]
        settings.save(paths["settings"])
        _store().delete(f"source:{args.key}")
        _print(f"Removed {args.key}.")
        return 0

    _print("NVR channels")
    if not settings.nvrs:
        _print("  none (koz-agent nvr set <host>)")
    for index, nvr in enumerate(settings.nvrs):
        prefix = "nvr" if index == 0 else f"nvr{index + 1}"
        channels = nvr.channels
        if args.refresh and not nvr.auth_failed_at:
            channels = _refresh_channels(settings, nvr) or channels
            settings.save(paths["settings"])
        note = "  (wrong login: run `nvr set` again)" if nvr.auth_failed_at else ""
        _print(f"  {nvr.host}{note}")
        for ch in channels:
            _print(f"    {prefix}:{ch['id']:<4} {ch['name']}")
    _print("Other sources")
    if not settings.sources:
        _print("  none (koz-agent sources add rtsp|file <name> <url|path>)")
    for source in settings.sources:
        _print(f"  {source.key:<20} {source.name}")
    _print("Generated scene (koz-agent run --scene <name>)")
    _print(f"  scenes: {', '.join(SCENES)}")
    for key, (_view, name, role) in CAMERAS.items():
        _print(f"  {key:<20} {name} ({role})")
    return 0


def _refresh_channels(settings, nvr) -> list[dict] | None:
    from .nvr import NvrAuthError, NvrClient, NvrError

    password = _store().get(nvr.secret_name)
    if not password:
        return None
    client = NvrClient(nvr.host, nvr.user, password, port=nvr.port)
    try:
        channels = [{"id": c.id, "name": c.name} for c in client.channels()]
        nvr.channels = channels
        return channels
    except NvrAuthError:
        nvr.auth_failed_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        log.error("%s: wrong NVR login; run `koz-agent nvr set %s`", nvr.host, nvr.host)
        return None
    except NvrError as exc:
        log.warning("%s: %s", nvr.host, exc)
        return None
    finally:
        client.close()


# --- run ----------------------------------------------------------------------------------


class NvrLink:
    """One NVR as the running agent sees it: its settings, password and a single ISAPI client.
    The client remembers a wrong login, so after one 401 nothing tries that NVR again."""

    def __init__(self, nvr, password: str, settings, settings_path: Path) -> None:
        from .nvr import NvrClient

        self.nvr = nvr
        self.password = password
        self.client = NvrClient(nvr.host, nvr.user, password, port=nvr.port)
        self._settings = settings
        self._settings_path = settings_path
        self._lock = threading.Lock()
        self._offset: int | None = None

    def failed(self) -> None:
        """A 401: remember it on disk until `koz-agent nvr set` is run again."""
        with self._lock:
            if not self.nvr.auth_failed_at:
                self.nvr.auth_failed_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                self._settings.save(self._settings_path)
                log.error(
                    "%s: wrong NVR login; run `koz-agent nvr set %s`", self.nvr.host, self.nvr.host
                )

    def login_ok(self) -> bool:
        from .nvr import NvrAuthError, NvrError

        try:
            self.client.time()
            return True
        except NvrAuthError:
            self.failed()
            return False
        except NvrError:
            return True  # unreachable is not a login problem: the stream keeps retrying

    def offset(self) -> int:
        from .nvr import NvrAuthError, parse_offset

        if self.nvr.time != "auto":
            return parse_offset(self.nvr.time)
        if self._offset is None:
            try:
                self._offset = self.client.time().offset_s
            except NvrAuthError:
                self.failed()
                raise
        return self._offset


def _build_sources(settings, clock, store, args, settings_path: Path):
    from .nvr import live_url
    from .sources import FileSource, NvrSource, RtspSource, WebcamSource, make_sim_sources

    if args.scene:
        start = int(clock.time()) - max(0.0, args.at)
        sims = make_sim_sources(
            args.scene, args.seed, clock, threaded=True, start=start, count=args.sim_cameras
        )
        return sims, {}
    sources, links = [], {}
    for index, nvr in enumerate(settings.nvrs):
        if nvr.auth_failed_at:
            log.error(
                "%s: wrong NVR login; run `koz-agent nvr set %s` (not retrying)", nvr.host, nvr.host
            )
            continue
        password = store.get(nvr.secret_name)
        if not password:
            log.error("%s: no NVR password stored; run `koz-agent nvr set %s`", nvr.host, nvr.host)
            continue
        if nvr.manual_channels:
            channels = nvr.channels
        else:
            channels = _refresh_channels(settings, nvr) or nvr.channels
        if nvr.auth_failed_at:
            settings.save(settings_path)
            continue
        link = NvrLink(nvr, password, settings, settings_path)
        prefix = "nvr" if index == 0 else f"nvr{index + 1}"
        first = len(sources)
        for ch in channels:
            key = f"{prefix}:{ch['id']}"
            url = live_url(
                nvr.host, int(ch["id"]), nvr.user, password, port=nvr.rtsp_port, stream=nvr.stream
            )
            main = live_url(
                nvr.host, int(ch["id"]), nvr.user, password, port=nvr.rtsp_port, stream=1
            )
            sources.append(
                NvrSource(
                    key,
                    ch["name"],
                    url,
                    int(ch["id"]),
                    clock=clock,
                    login_check=link.login_ok,
                    main_url=main if nvr.stream == 2 else None,
                )
            )
            links[key] = link
        channels_of_nvr = sources[first:]
        for source in channels_of_nvr:
            source.siblings = channels_of_nvr
    for source in settings.sources:
        if source.kind == "rtsp":
            url = store.get(source.secret_name)
            if url:
                sources.append(RtspSource(source.key, source.name, url, clock=clock))
        elif source.kind == "file":
            sources.append(FileSource(source.key, source.name, source.target, clock=clock))
        elif source.kind == "webcam":
            sources.append(
                WebcamSource(
                    source.key,
                    source.name,
                    int(source.target or 0),
                    allow=settings.allow_webcam,
                    clock=clock,
                )
            )
    return sources, links


class CannotRun(Exception):
    """The box can't run here as it is set up (no cameras, no detector, the port taken)."""


EXIT_STOP, EXIT_RESTART = 0, 75  # the worker's exit codes (§14.1, §14.6)


def cmd_run(args) -> int:
    """``run``: one box per user and data folder (§14.1); the supervisor that runs the worker, or
    with ``--no-supervisor`` (tests, debugging) the box itself in this process."""
    from .control import local_key
    from .instance import InstanceLock
    from .settings import Settings

    paths = _paths()
    settings = Settings.load(paths["settings"])
    lock = InstanceLock(paths["root"])
    if not lock.acquire():
        port = args.port or settings.status_port
        _print(f"Ko‘z is already running (Ko‘z allaqachon ishlayapti): http://127.0.0.1:{port}")
        return 0
    try:
        local_key(paths["root"], create=True)
        if args.no_supervisor:
            return _run_here(args, settings)
        return _supervise(args, settings)
    finally:
        lock.release()


def _supervise(args, settings) -> int:
    from .firstrun import has_cameras
    from .logutil import setup_logging
    from .supervisor import Supervisor, worker_command

    if not (args.scene or has_cameras(settings)):  # nothing to run: no worker to start again
        _print(NO_CAMERAS)
        return 2
    paths = _paths()
    setup_logging(paths["logs"], verbose=args.verbose, shared=True)
    rest = [arg for arg in getattr(args, "argv", ["run"])[1:] if arg != "--no-supervisor"]
    if not BACKGROUND:
        _print(f"Ko‘z {__version__}: the box starts (Ctrl+C or closing this window stops it).")
    supervisor = Supervisor(
        worker_command(rest),
        paths["root"],
        keep_awake=settings.keep_awake,
        background=BACKGROUND,
    )
    code = supervisor.run()
    if not BACKGROUND:
        _print("Ko‘z stopped (Ko‘z to‘xtadi).")
    return code


def _run_here(args, settings) -> int:
    """``run --no-supervisor``: the box in this process (it keeps the PC awake too)."""
    from .health import Supervision
    from .power import KeepAwake

    awake = KeepAwake(settings.keep_awake)
    awake.hold()
    try:
        return run_box(args, supervision=Supervision(background=BACKGROUND, awake=awake.held))
    except CannotRun as exc:
        _print(str(exc))
        return 2
    finally:
        awake.release()


def cmd_worker(args) -> int:
    """``worker`` (hidden): the box under its supervisor (§14.1). It beats over the supervisor's
    pipe, stops when told (or when the supervisor is gone) and ends with 0 (stop), 75 (restart),
    1 (an error, told to the supervisor) or 2 (it can't run as it is set up)."""
    import signal

    from .health import Supervision
    from .heartbeat import STARTUP_S, Heart, WorkerLink, clean_detail, crash_detail

    link = WorkerLink.from_env()
    if link is None:  # started by hand: one process, as `run --no-supervisor`
        args.no_supervisor = True
        return cmd_run(args)
    supervision = Supervision.from_info(link.info)
    supervision.on_sent = lambda froms: link.send(sent=froms)  # those pauses are in Daybook
    stop = threading.Event()
    heart = Heart(link, frozen_file=_paths()["logs"] / "koz-hang.txt")
    heart.stamp("startup", STARTUP_S)
    heart.start()

    def on_message(message: dict) -> None:
        if message.get("eof"):
            log.warning("the supervisor is gone: the worker stops")
            stop.set()
        elif message.get("stop"):
            stop.set()
        elif message.get("pause"):
            supervision.add_pause(message["pause"])
        elif "awake" in message:
            supervision.awake = bool(message["awake"])

    link.listen(on_message)
    with contextlib.suppress(ValueError):  # Ctrl+C is the supervisor's: it stops the worker
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, lambda *_args: stop.set())
    exit_code = [EXIT_STOP]
    try:
        code = run_box(args, stop=stop, heart=heart, supervision=supervision, exit_code=exit_code)
    except CannotRun as exc:
        log.error("%s", exc)
        link.send(crash=clean_detail(str(exc)))
        code = 2
    except BaseException as exc:  # the error's last line goes to runs.jsonl and Daybook
        log.exception("the worker failed")
        link.send(crash=crash_detail(exc))
        code = 1
    heart.stop()
    link.close()
    logging.shutdown()
    with contextlib.suppress(Exception):
        sys.stdout.flush()
        sys.stderr.flush()
    os._exit(code)  # no waiting for threads still on a camera or the network


REPLAN_AFTER_S = 30.0  # the enabled cameras changed and stayed so this long: models again (§12.4)
NO_CAMERAS = (
    "No cameras. Add an NVR (`koz-agent nvr set <host>`) or a source, or try "
    "`koz-agent run --scene demo`."
)


def run_box(
    args,
    *,
    stop: threading.Event | None = None,
    heart=None,
    supervision=None,
    exit_code: list[int] | None = None,
) -> int:
    """The box itself, in this process: the cameras, the detector, Daybook and the status page,
    until ``stop`` is set (or Ctrl+C, or ``--duration``). Returns the exit code: 0, or 75 when the
    local API asked for a restart. Raises ``CannotRun``."""
    from .agent import Agent, CameraConfig
    from .client import DaybookClient
    from .control import local_key
    from .detectors import MIN_BUDGET, DetectorError, Replanner, SimDetector, plan_detectors
    from .heartbeat import STARTUP_S
    from .logutil import setup_logging
    from .model import ModelError, ensure_model
    from .outbox import Outbox
    from .recorder import Recorder, ffmpeg_exe, pick_encoder
    from .scene import suggest_zones
    from .settings import Settings
    from .status import StatusServer
    from .video import pick_live_encoder

    paths = _paths()
    setup_logging(paths["logs"], verbose=args.verbose)
    try:
        import cv2

        cv2.setNumThreads(2)
    except Exception:  # pragma: no cover
        pass
    settings = Settings.load(paths["settings"])
    store = _store()
    clock = SystemClock()
    sources, nvr_of = _build_sources(settings, clock, store, args, paths["settings"])
    if not sources:
        raise CannotRun(NO_CAMERAS)
    stop = stop or threading.Event()
    exit_code = exit_code if exit_code is not None else [EXIT_STOP]

    def stamp() -> None:  # the start is slow (streams, the detector): it still turns
        if heart is not None:
            heart.stamp("startup", STARTUP_S)

    detector_name = args.detector or ("sim" if args.scene else settings.detector)
    sim = SimDetector()
    token = store.get("token")
    client = None
    if settings.server and token and not args.offline:
        client = DaybookClient(settings.server, token, clock=clock)
    outbox = Outbox(paths["outbox"]) if client else None
    ffmpeg = ffmpeg_exe()
    encoder = pick_encoder(ffmpeg)
    # Live video through Daybook (§13) needs ffmpeg with SRT and a browser-friendly encoder.
    video_encoder = None if args.no_video or not client else pick_live_encoder(ffmpeg)
    # A camera wall of the generated scene has nothing worth recording.
    record = not args.no_record and not (args.scene and args.sim_cameras > 2)
    recorder = (
        Recorder(
            paths["recordings"], clock, ffmpeg=ffmpeg, encoder=encoder, fps=settings.record_fps
        )
        if record
        else None
    )
    defaults = {
        key: CameraConfig(name=s["name"], role=s["role"], enabled=True, zones=s["zones"])
        for key, s in suggest_zones(args.sim_cameras if args.scene else 2).items()
    }

    nvr_clip = nvr_snapshot = None
    if nvr_of:
        nvr_clip, nvr_snapshot = _nvr_callbacks(nvr_of, ffmpeg, encoder)

    # The agent first (its cached config says which cameras are enabled, for the plan), then the
    # status page, so it answers while the detector is measured.
    agent = Agent(
        clock=clock,
        sources=sources,
        detector_for=lambda _source: sim,
        client=client,
        outbox=outbox,
        recorder=recorder,
        defaults=defaults,
        max_inferences_per_s=args.budget or MIN_BUDGET,
        lang=args.lang or settings.language,
        config_cache=paths["config"],
        nvr_clip=nvr_clip,
        nvr_snapshot=nvr_snapshot,
        detector_name=detector_name,
        encoder=encoder,
        ffmpeg=ffmpeg,
        video_encoder=video_encoder,
    )
    if client is not None and agent.agent_info is None:
        agent.agent_info = settings.agent  # until the first config/ (the box's id for §12.1)
    if supervision is not None:
        agent.supervision = supervision
    stamp()

    def control(action: str) -> None:  # §14.6: koz-agent stop / restart
        log.info("the local API asked for a %s", action)
        exit_code[0] = EXIT_RESTART if action == "restart" else EXIT_STOP
        stop.set()

    status = StatusServer(
        agent,
        host=args.host,
        port=args.port or settings.status_port,
        local_key=local_key(paths["root"], create=True),
        on_control=control,
    )
    try:
        port = status.start()
    except OSError as exc:
        port = args.port or settings.status_port
        raise CannotRun(f"The status page cannot start on port {port}: {exc}") from exc

    detectors = None
    if detector_name == "yolox":
        cameras = agent.planned_cameras()
        log.info("measuring the detector on this PC for %d cameras…", cameras)
        try:
            detectors = plan_detectors(
                lambda name: ensure_model(paths["root"], name=name),
                device=args.device or settings.device,
                model=args.model or settings.model,
                legacy_norm=settings.legacy_norm,
                cpu_helpers=args.cpu_helpers,
                cameras=cameras,
                analysis_fps=ANALYSIS_FPS,
            )
        except (ModelError, OSError, DetectorError, ValueError) as exc:
            status.stop()
            raise CannotRun(f"The detector cannot start: {exc}") from exc
    stamp()
    plan = _use_plan(agent, status, args, settings, detectors, sim)
    agent.start()
    if heart is not None:  # from now on each loop of the box is watched (§14.1)
        heart.watch(agent.loop_turns)
        heart.watch(status.loop_turns)
        heart.forget("startup")
    what = f"scene {args.scene}" if args.scene else f"{len(sources)} cameras"
    server = settings.server if client else "not paired (local only)"
    label = detectors.note if detectors is not None else detector_name
    _print(f"Ko‘z agent {__version__} · {what} · detector {label} · encoder {encoder or 'none'}")
    if client is not None:
        _print(
            f"Live video to Daybook: {video_encoder}"
            if video_encoder
            else "Live video to Daybook: off (pictures only)"
        )
    _print(
        f"Speed: {plan['budget']:g} analyses/s for all cameras, {plan['workers']} workers, "
        f"up to {plan['max_fps']:g}/s per camera while watched on this PC"
        + (f" (measured {plan['measured']})" if plan.get("measured") else "")
    )
    _print(f"Daybook: {server}")
    _print(f"Status page: http://{args.host}:{port}   (Ctrl+C to stop)")
    replanner = Replanner(detectors, REPLAN_AFTER_S) if detectors is not None else None
    started = time.monotonic()
    try:
        while not stop.wait(1.0):
            if args.duration and time.monotonic() - started > args.duration:
                break
            if replanner is not None:
                again = replanner.tick(time.monotonic(), agent.planned_cameras())
                if again is not None:
                    log.info("%d cameras enabled: the detector plan again", again.cameras)
                    _use_plan(agent, status, args, settings, again, sim)
    except KeyboardInterrupt:
        pass
    _print("Stopping…")
    agent.stop()
    status.stop()
    if client:
        client.close()
    if outbox:
        outbox.close()
    return exit_code[0]


def _use_plan(agent, status, args, settings, detectors, sim) -> dict:
    """Give the agent a detector plan (§12.4); the status page's and the log's report of it."""
    plan = _speed_plan(args, settings, detectors)
    hardware = _hardware_report(detectors, plan["budget"])
    status.hardware = agent.hardware = hardware
    pool = detectors.pool if detectors is not None else None
    agent.max_live_fps = max(1.0, float(plan["max_fps"]))
    agent.device = plan["device"]

    def detector_for(source):
        if source.kind == "sim" and pool is None:
            return sim
        return pool or sim

    agent.set_detectors(
        detector_for,
        precise=detectors.precise if detectors is not None else None,
        precise_cost=detectors.precise_cost if detectors is not None else 1.0,
        budget=plan["budget"],
        workers=plan["workers"],
        name=pool.full_name if pool is not None else agent.detector_name,
    )
    return plan


# --- status, stop, restart (§14.1, §14.6) ------------------------------------------------------


def _hold(args) -> None:
    """``--pause`` (the Start menu's restart shortcut): keep the window, opened for this command
    alone, until Enter, so its answer can be read. Never without it: the installer runs ``stop``
    and ``restart`` in a hidden window and waits for them."""
    if not getattr(args, "pause", False):
        return
    try:
        interactive = sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError):
        interactive = False
    if interactive:
        with contextlib.suppress(EOFError, KeyboardInterrupt):
            input("\nOynani yopish uchun Enter bosing (press Enter to close)… ")


def _box_port() -> tuple[Path, int, object]:
    from .settings import Settings

    paths = _paths()
    settings = Settings.load(paths["settings"])
    return paths["root"], settings.status_port, settings


def cmd_status(args) -> int:
    """``status``: whether the box runs, since when, its worker and its last stop; 0 when it
    runs, 3 when it doesn't (as ``systemctl status``)."""
    from .control import state, state_lines

    root, port, _settings = _box_port()
    found = state(root, port)
    if args.json:
        _print(json.dumps(found, ensure_ascii=False, indent=2))
    else:
        for line in state_lines(found):
            _print(line)
        _hold(args)
    return 0 if found["running"] else 3


def cmd_stop(args) -> int:
    from .control import stop_box

    root, port, _settings = _box_port()
    said = stop_box(root, port)
    _print(
        {
            "not_running": "Ko‘z ishlamayapti (Ko‘z is not running).",
            "stopped": "Ko‘z to‘xtatildi (Ko‘z stopped).",
            "ended": "Ko‘z javob bermadi va to‘xtatildi (Ko‘z did not answer and was ended).",
            "failed": "Ko‘zni to‘xtatib bo‘lmadi (could not stop Ko‘z).",
        }[said]
    )
    _hold(args)
    return 1 if said == "failed" else 0


def _refresh_task() -> None:
    """Windows: a start-with-Windows task left by an older box gets this box's form (§14.3)."""
    if sys.platform == "win32":
        from .firstrun import refresh_autostart

        with contextlib.suppress(Exception):
            refresh_autostart()


def cmd_restart(args) -> int:
    from .control import restart_box, status_url
    from .firstrun import has_cameras
    from .instance import running

    root, port, settings = _box_port()
    if not running(root) and not has_cameras(settings):
        _print("Hali sozlanmagan (not set up yet): «Ko‘z sozlash» (koz-agent setup).")
        _hold(args)
        return 2
    _refresh_task()  # a silent update from 0.3 runs restart: its log-on-only task is replaced
    _print("Ko‘z qayta ishga tushirilmoqda (restarting Ko‘z)…")
    said = restart_box(root, port)
    _print(
        {
            "restarted": "Ko‘z qayta ishga tushdi (Ko‘z restarted).",
            "started": "Ko‘z fonda ishga tushdi (Ko‘z started in the background).",
            "starting": "Ko‘z fonda ishga tushmoqda (Ko‘z is starting in the background).",
            "failed": "Ko‘zni qayta ishga tushirib bo‘lmadi (could not restart Ko‘z).",
        }[said]
    )
    if said != "failed":
        _print(f"Holat sahifasi (status page): {status_url(port)}")
    _hold(args)
    return 1 if said == "failed" else 0


RECORD_MAX_MINUTES = 30.0


def _nvr_record(args, settings, store) -> int:
    """``nvr record``: the NVR's own stream copied as it comes (no re-encoding) to MP4 files, all
    channels at once, so tuning can replay a busy moment. Only when someone types it."""
    import subprocess
    from datetime import datetime

    from .logutil import mask_url
    from .nvr import live_url, parse_channel_list
    from .recorder import ffmpeg_exe
    from .sources import slug

    nvr = settings.nvr(args.host) if args.host else (settings.nvrs[0] if settings.nvrs else None)
    if nvr is None:
        _print("No NVR yet. Add one with `koz-agent nvr set <host>`.")
        return 2
    if nvr.auth_failed_at:
        _print("The NVR's login is marked wrong; run `koz-agent nvr set` first.")
        return 2
    password = store.get(f"nvr:{nvr.host}:password")
    ffmpeg = ffmpeg_exe()
    if not password or not ffmpeg:
        _print("No saved NVR password." if not password else "No ffmpeg on this PC.")
        return 2
    try:
        channels = parse_channel_list(args.channels)
    except ValueError as exc:
        _print(f"--channels: {exc}")
        return 2
    seconds = max(5.0, min(args.minutes, RECORD_MAX_MINUTES) * 60.0)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
    out = Path(args.out).expanduser() if args.out else Path.home() / "Videos" / "koz-tuning" / stamp
    out.mkdir(parents=True, exist_ok=True)
    names = {int(ch["id"]): ch.get("name", "") for ch in nvr.channels if "id" in ch}
    jobs = []
    for channel in channels:
        url = live_url(
            nvr.host, channel, nvr.user, password, port=nvr.rtsp_port, stream=1 if args.main else 2
        )
        name = slug(names.get(channel, "") or f"kamera-{channel}")
        target = out / f"{stamp}_ch{channel:02d}_{name}.mp4"
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp"]
        cmd += ["-i", url, "-t", f"{seconds:.0f}", "-map", "0:v:0", "-c", "copy"]
        cmd += ["-movflags", "+faststart", "-y", str(target)]
        jobs.append((channel, target, mask_url(url), subprocess.Popen(cmd, stderr=subprocess.PIPE)))
    length = f"{seconds:.0f} s" if seconds < 90 else f"{seconds / 60:.0f} min"
    _print(f"Recording {len(jobs)} channel(s) for {length} into {out} …")
    failed = 0
    for channel, target, shown, proc in jobs:
        _out, err = proc.communicate()
        if proc.returncode != 0 or not target.exists() or target.stat().st_size == 0:
            failed += 1
            detail = (err or b"").decode(errors="replace").replace(password, "***").strip()
            _print(f"  channel {channel}: failed ({shown}): {detail[-200:] or proc.returncode}")
        else:
            _print(f"  channel {channel}: {target.name} ({target.stat().st_size // 1024} KB)")
    _print("These videos show customers: keep them on this PC and delete them after tuning.")
    return 1 if failed else 0


def _speed_plan(args, settings, detectors) -> dict:
    """How fast to analyse (§12.4): what was asked, else the plan's budget (on the CPU 60 % of
    what was measured here, at least 4, and 4 per watched camera; on a GPU 80 % and 12 per
    watched camera); for the generated scene (no detector at all), plenty."""
    from .detectors import _rates

    if detectors is None:
        plan = {"device": "cpu", "workers": 2, "budget": 400.0, "max_fps": 12.0}
    else:
        pool = detectors.pool
        plan = {
            "device": pool.device,
            # one more worker for the precise model, so the counters never wait behind the rest
            "workers": pool.size + (1 if detectors.precise is not None else 0),
            "budget": detectors.budget,
            "max_fps": 12.0 if pool.device in ("cuda", "dml") else settings.max_live_fps,
            "measured": _rates(detectors.measured) if detectors.measured else None,
        }
    if args.workers:
        plan["workers"] = args.workers
    if args.budget:
        plan["budget"] = args.budget
    if args.max_fps:
        plan["max_fps"] = args.max_fps
    return plan


ANALYSIS_FPS = 2.0  # a camera's analyses a second by default (§5.2 analysis_fps), for the plan


def _camera_count(settings) -> int:
    """The cameras this box knows: its NVRs' channels and its other sources."""
    return sum(len(nvr.channels) for nvr in settings.nvrs) + len(settings.sources)


def _hardware_report(detectors, budget: float) -> dict:
    """This PC and what the plan chose (§12.4), in the log at the start of ``run``; the status
    page's ``hardware`` block."""
    from .hardware import detect, plan_json, plan_lines

    pc = detect()
    lines = pc.lines()
    if detectors is not None:
        lines += plan_lines(detectors, budget=budget)
    else:
        lines.append("Engine: none (the generated scene's own boxes)")
    for line in lines:
        log.info("%s", line)
    return plan_json(pc, detectors, budget)


def _nvr_callbacks(links: dict, ffmpeg: str | None, encoder: str | None):
    from .nvr import NvrAuthError, NvrError, playback_url
    from .recorder import ClipError, cut_nvr_clip

    def nvr_clip(cam, start: float, end: float):
        link = links[cam.key]
        if not ffmpeg or not encoder:
            raise ClipError("nvr_error", "no H.264 encoder on this PC")
        if link.nvr.auth_failed_at:
            raise ClipError("nvr_error", "wrong NVR login")
        try:
            offset = link.offset()
        except NvrError as exc:  # NvrAuthError included
            raise ClipError("nvr_error", str(exc)) from exc
        url = playback_url(
            link.nvr.host,
            cam.source.channel,
            start,
            end,
            link.nvr.user,
            link.password,
            offset_s=offset,
            port=link.nvr.rtsp_port,
        )
        return cut_nvr_clip(ffmpeg, encoder, url, min(60.0, end - start))

    def nvr_snapshot(cam) -> bytes | None:
        link = links[cam.key]
        try:
            return link.client.snapshot(cam.source.channel)
        except NvrAuthError:
            link.failed()
            raise

    return nvr_clip, nvr_snapshot


# --- selftest -----------------------------------------------------------------------------


def cmd_selftest(args) -> int:
    import numpy as np

    from .client import DaybookClient, DaybookError, OfflineError, RevokedError
    from .detectors import YoloxDetector, cuda_available, dml_available, plan_detectors
    from .model import MODELS, ModelError, ensure_model
    from .recorder import ffmpeg_exe, listed_encoders, pick_encoder
    from .settings import Settings

    paths = _paths()
    ok = True
    _print(
        f"Ko‘z agent {__version__} on {platform.system()} {platform.release()}, "
        f"Python {platform.python_version()}"
    )
    _print(f"Data folder: {paths['root']}")

    shown = [-1]

    def progress(done: int, total: int | None) -> None:
        percent = done * 100 // total if total else -1
        if percent // 10 != shown[0] // 10 or percent == 100:
            shown[0] = percent
            _print(f"\r  downloading the model… {percent}%", end="")

    blank = np.zeros((540, 960, 3), np.uint8)
    have: dict[str, Path] = {}
    for name in ("tiny", "s"):
        spec = MODELS[name]
        try:
            shown[0] = -1
            started = time.perf_counter()
            path = ensure_model(
                paths["root"], name=name, download=not args.no_download, progress=progress
            )
            if time.perf_counter() - started > 2:
                _print("")
            have[name] = path
            _print(
                f"Model: {spec.label} ({path.stat().st_size / 1e6:.1f} MB), "
                f"SHA-256 {spec.sha256[:12]}… ok"
            )
        except (ModelError, OSError) as exc:
            if name == "tiny":
                ok = False
            _print(f"Model: {spec.label} FAILED — {exc}")
    gpus = [d for d, ok in (("cuda", cuda_available()), ("dml", dml_available())) if ok]
    devices = ["cpu", *gpus]
    if not gpus:
        _print("GPU: this ONNX Runtime has no CUDA or DirectML provider (CPU only; see README)")
    for device in devices:
        workers = 1  # one caller per session: more were measured slower on the GPU
        for name, path in have.items():
            spec = MODELS[name]
            try:
                load_started = time.perf_counter()
                detector = YoloxDetector(path, device=device, label=spec.label)
                load_ms = (time.perf_counter() - load_started) * 1000
                first_started = time.perf_counter()
                detector.detect_image(blank)
                first_ms = (time.perf_counter() - first_started) * 1000
                median_ms = detector.benchmark(blank, runs=args.runs, warmup=1)
                rate = detector.throughput(blank, threads=workers, seconds=1.0)
            except Exception as exc:  # a broken GPU must not hide the CPU's numbers
                if device == "cpu" and name == "tiny":
                    ok = False
                _print(f"Inference ({spec.label}, {device.upper()}): FAILED — {exc}")
                continue
            h, w = spec.size
            _print(
                f"Inference ({spec.label} {w}×{h}, {device.upper()}) on a blank 960×540 frame: "
                f"{median_ms:.1f} ms median of {args.runs} (first {first_ms:.0f} ms, load "
                f"{load_ms:.0f} ms) → {rate:.0f} frames/s with {workers} "
                f"worker{'s' if workers > 1 else ''}"
            )
    if "tiny" in have:
        try:
            plan = plan_detectors(
                lambda name: (
                    have.get(name) or ensure_model(paths["root"], name=name, download=False)
                ),
                cameras=_camera_count(Settings.load(paths["settings"])),
                analysis_fps=ANALYSIS_FPS,
            )
            _print(
                f"`koz-agent run` uses: {plan.note}, about {plan.budget:g} analyses a second for "
                "all cameras (change with --device, --model, --cpu-helpers and --budget)"
            )
        except Exception as exc:
            _print(f"`koz-agent run`: the detector plan FAILED — {exc}")

    ffmpeg = ffmpeg_exe()
    if ffmpeg:
        listed = listed_encoders(ffmpeg)
        have = [n for n in ("h264_mf", "libopenh264", "libx264") if n in listed]
        chosen = pick_encoder(ffmpeg)
        _print(
            f"ffmpeg: {Path(ffmpeg).name}; H.264 encoders in this build: "
            f"{', '.join(have) or 'none'}; recorder uses: {chosen or 'none (no recording)'}"
        )
    else:
        _print("ffmpeg: not available on this platform (no recording)")

    settings = Settings.load(paths["settings"])
    token = _store().get("token")
    if settings.server and token:
        client = DaybookClient(settings.server, token, retries=1)
        try:
            client.config()
            _print(f"Daybook: {settings.server} reachable, token accepted")
        except RevokedError:
            ok = False
            _print(f"Daybook: {settings.server} refused the token (pair this box again)")
        except OfflineError as exc:
            ok = False
            _print(f"Daybook: {settings.server} not reachable ({exc.detail})")
        except DaybookError as exc:
            ok = False
            _print(f"Daybook: {settings.server} answered {exc}")
        finally:
            client.close()
    else:
        _print("Daybook: not paired yet (koz-agent pair <url> <code>)")
    for nvr in settings.nvrs:
        stored = "password stored" if _store().get(nvr.secret_name) else "no password"
        state = "wrong login" if nvr.auth_failed_at else stored
        _print(f"NVR {nvr.host}: {len(nvr.channels)} channels, {state}")
    return 0 if ok else 1


# --- speed and setup ------------------------------------------------------------------------


def cmd_speed(args) -> int:
    """``speed``: what this PC has and what ``run`` chooses on it for its cameras (§12.4)."""
    from .detectors import MIN_BUDGET, DetectorError, _rate, choose_models, plan_detectors
    from .hardware import detect, plan_lines
    from .model import MODELS, ModelError, ensure_model
    from .settings import Settings

    paths = _paths()
    settings = Settings.load(paths["settings"])
    cameras = _camera_count(settings) if args.cameras is None else max(0, args.cameras)
    _print(f"Ko‘z agent {__version__}: what this PC can do")
    for line in detect().lines():
        _print(line)
    _print("Measuring the detector on this PC (a few seconds, up to a minute)…")
    try:
        plan = plan_detectors(
            lambda name: ensure_model(paths["root"], name=name, download=not args.no_download),
            device=args.device or settings.device,
            model=args.model or settings.model,
            legacy_norm=settings.legacy_norm,
            cameras=cameras,
            analysis_fps=ANALYSIS_FPS,
        )
    except (ModelError, OSError, DetectorError, ValueError) as exc:
        _print(f"The detector cannot start: {exc}")
        return 1
    if not plan.rates():  # the CPU's quiet plan measures nothing: say what it does here
        first = plan.pool.detectors[0]
        plan.measured[f"{plan.engine}-{first.full_name.removeprefix('yolox-')}"] = _rate(first)
    for line in plan_lines(plan):
        _print(line)
    rates = plan.rates()
    if len(rates) > 1 and (args.model or settings.model) == "auto":
        _print(f"With other numbers of cameras ({ANALYSIS_FPS:g} analyses a second each):")
        for count in (4, 8, 16, 24, 32):
            need = max(MIN_BUDGET, count * ANALYSIS_FPS)
            main, precise = choose_models(rates, need, plan.headroom)
            text = f"{MODELS[main].label} on every camera"
            if precise:
                text += f", {MODELS[precise].label} at the counters"
            _print(f"  {count:>2} cameras: {text}")
    from .recorder import ffmpeg_exe
    from .video import pick_live_encoder

    live = pick_live_encoder(ffmpeg_exe())
    _print(
        f"Live video to Daybook (§13): {live} over SRT"
        if live
        else "Live video to Daybook (§13): not possible here (pictures only)"
    )
    return 0


def cmd_setup(_args) -> int:
    from .firstrun import run_setup

    return run_setup()


# --- devserver ----------------------------------------------------------------------------


def cmd_devserver(args) -> int:
    from .devserver import FakeDaybook

    fake = FakeDaybook(auto_setup=args.auto_setup, enable_all=args.enable_all)
    code = fake.new_code()
    server = fake.serve(port=args.port)
    url = f"http://127.0.0.1:{server.server_address[1]}"
    _print(f"Fake Daybook on {url} (device API only, in memory)")
    _print(f"Pair a box with:  koz-agent pair {url} {code}")
    started = time.monotonic()
    try:
        while not args.duration or time.monotonic() - started < args.duration:
            time.sleep(5)
            _print(
                f"  cameras {len(fake.cameras)} · live reports {len(fake.lives)} · "
                f"stat rows {len(fake.stats)} · events {len(fake.events)} · "
                f"snapshots {len(fake.snapshots)}"
            )
    except KeyboardInterrupt:
        pass
    server.shutdown()
    return 0


# --- the parser ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    from .scene import SCENES

    parser = argparse.ArgumentParser(prog="koz-agent", description="Daybook Ko‘z box")
    parser.add_argument("--version", action="version", version=f"koz-agent {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar=COMMANDS)

    p = sub.add_parser("pair", help="pair this PC with Daybook (once)")
    p.add_argument("server", help="Daybook's address, e.g. https://daybook.example")
    p.add_argument("code", help="the pairing code from Daybook, e.g. KOZ-7F3K-92QD")
    p.set_defaults(func=cmd_pair)

    p = sub.add_parser("nvr", help="the NVR's login")
    nvr_sub = p.add_subparsers(dest="nvr_cmd", required=True)
    s = nvr_sub.add_parser("set", help="store the NVR's user and password (asked, not shown)")
    s.add_argument("host")
    s.add_argument("--port", type=int, default=80, help="ISAPI (HTTP) port, default 80")
    s.add_argument(
        "--rtsp-port", type=int, help="the NVR's RTSP port (default: asked from the NVR, else 554)"
    )
    s.add_argument("--user", help="the NVR user (asked when left out)")
    s.add_argument(
        "--time",
        default="auto",
        help="how the NVR reads playback times: auto (its own zone), utc, or +05:00",
    )
    s.add_argument(
        "--channels",
        metavar="LIST",
        help="the channels to read, e.g. 1-24 or 1,3,5-8, when the NVR cannot list them",
    )
    s.add_argument(
        "--stream",
        choices=("sub", "main"),
        default="sub",
        help="sub-stream (default, light) or main stream (sharp, heavy: few cameras only)",
    )
    nvr_sub.add_parser("list", help="the NVRs this box knows")
    rec = nvr_sub.add_parser(
        "record", help="save a few minutes of some channels to MP4 on this PC (for tuning)"
    )
    rec.add_argument("--channels", required=True, metavar="LIST", help="e.g. 6 or 5,6,9")
    rec.add_argument("--minutes", type=float, default=5.0, help="how long, at most 30 (5)")
    rec.add_argument("--out", help="the folder (default ~/Videos/koz-tuning/<date and time>)")
    rec.add_argument("--host", help="which NVR (default: the first one)")
    rec.add_argument("--main", action="store_true", help="the main stream (sharp, heavy)")
    r = nvr_sub.add_parser("remove", help="forget an NVR and its password")
    r.add_argument("host")
    p.set_defaults(func=cmd_nvr)

    p = sub.add_parser("sources", help="NVR channels, RTSP sources and scenes")
    p.add_argument(
        "--suggest-zones", action="store_true", help="print zone JSON that fits the generated scene"
    )
    p.add_argument("--refresh", action="store_true", help="ask the NVRs for their channels now")
    p.add_argument(
        "--sim-cameras", type=int, default=2, metavar="N", help="with --suggest-zones: a wall of N"
    )
    src_sub = p.add_subparsers(dest="src_cmd")
    a = src_sub.add_parser("add", help="add an RTSP stream or a video file")
    a.add_argument("kind", choices=("rtsp", "file"))
    a.add_argument("name")
    a.add_argument("target", help="rtsp://… or a file path")
    r = src_sub.add_parser("remove", help="remove a source")
    r.add_argument("key")
    p.set_defaults(func=cmd_sources)

    p = sub.add_parser("run", help="the box (supervised, §14), with the status page on :8737")
    _run_options(p, SCENES)
    p.add_argument(
        "--no-supervisor",
        action="store_true",
        help="run the box in this one process (tests, debugging): nothing starts it again",
    )
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("status", help="is the box running, since when, and its last stop")
    p.add_argument("--json", action="store_true", help="as JSON")
    p.add_argument("--pause", action="store_true", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("stop", help="stop the running box")
    p.add_argument("--pause", action="store_true", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_stop)

    p = sub.add_parser("restart", help="restart the box (start it when it isn't running)")
    p.add_argument("--pause", action="store_true", help=argparse.SUPPRESS)  # the shortcut's
    p.set_defaults(func=cmd_restart)

    p = sub.add_parser("worker")  # the supervisor's child (§14.1): not for people, no help line
    _run_options(p, SCENES)
    p.set_defaults(func=cmd_worker, no_supervisor=False)

    p = sub.add_parser("selftest", help="model, inference speed, encoder, server reachability")
    p.add_argument("--no-download", action="store_true")
    p.add_argument("--runs", type=int, default=20)
    p.set_defaults(func=cmd_selftest)

    p = sub.add_parser(
        "speed", help="this PC's CPU, RAM and GPU, and the detector run chooses on it"
    )
    p.add_argument("--no-download", action="store_true", help="use only models already here")
    p.add_argument(
        "--cameras",
        type=int,
        metavar="N",
        help="plan for N cameras (default: the cameras this box knows)",
    )
    _detector_options(p)
    p.set_defaults(func=cmd_speed)

    p = sub.add_parser(
        "setup", help="pair, the NVR's login and starting with Windows, asked step by step"
    )
    p.set_defaults(func=cmd_setup)

    p = sub.add_parser("devserver", help="a fake Daybook for trying a box locally")
    p.add_argument("--port", type=int, default=8780)
    p.add_argument(
        "--auto-setup",
        action="store_true",
        help="enable scene cameras with their suggested zones as they arrive",
    )
    p.add_argument(
        "--enable-all", action="store_true", help="enable every camera as it arrives (NVR too)"
    )
    p.add_argument("--duration", type=float, default=0, help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_devserver)
    return parser


def _run_options(p: argparse.ArgumentParser, scenes) -> None:
    """``run``'s options, which the supervisor passes on to its worker as they were typed."""
    p.add_argument("--scene", choices=scenes, help="the generated scene instead of cameras")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument(
        "--at",
        type=float,
        default=0.0,
        metavar="SECONDS",
        help="start the scene this many seconds into its loop (e.g. 150: the rush)",
    )
    p.add_argument(
        "--sim-cameras",
        type=int,
        default=2,
        metavar="N",
        help="with --scene: N cameras (pairs of further pharmacies), e.g. 24 for a camera wall",
    )
    p.add_argument("--detector", choices=("yolox", "sim"))
    _detector_options(p)
    p.add_argument(
        "--host", default="127.0.0.1", help="status page address (default 127.0.0.1, loopback)"
    )
    p.add_argument("--port", type=int, help="status page port (default 8737)")
    p.add_argument(
        "--budget",
        type=float,
        metavar="N",
        help="inferences a second for all cameras together (default 6 on the CPU)",
    )
    p.add_argument(
        "--workers", type=int, metavar="N", help="analysis threads (default: one per detector)"
    )
    p.add_argument(
        "--cpu-helpers",
        type=int,
        metavar="N",
        help="extra YOLOX-tiny sessions on the CPU, next to the GPU or the first CPU one "
        "(default 0; each adds speed and heat)",
    )
    p.add_argument(
        "--max-fps",
        type=float,
        metavar="N",
        help="per camera while a dashboard on this PC watches it (default 4 on the CPU)",
    )
    p.add_argument("--lang", choices=("uz", "ru", "en"))
    p.add_argument("--offline", action="store_true", help="do not talk to Daybook")
    p.add_argument(
        "--no-record",
        action="store_true",
        help="no rolling recording of counter cameras (clips then come from the NVR)",
    )
    p.add_argument(
        "--no-video",
        action="store_true",
        help="never publish live video to Daybook's relay (§13); the live view keeps pictures",
    )
    p.add_argument("--duration", type=float, default=0, help=argparse.SUPPRESS)
    p.add_argument("-v", "--verbose", action="store_true")


def _detector_options(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--device",
        choices=("auto", "cpu", "cuda", "dml"),
        help="where YOLOX runs: auto (CUDA, then DirectML, when one works, else the CPU), cpu, "
        "cuda (an NVIDIA GPU) or dml (DirectML: any DirectX 12 GPU on Windows)",
    )
    p.add_argument(
        "--model",
        choices=("auto", "tiny", "s", "max"),
        help="auto: on a GPU the most accurate of YOLOX-m, -s and -tiny that keeps up with the "
        "cameras, the next one at the counters; tiny on the CPU. tiny or s: that model alone. "
        "max: s on every camera and YOLOX-m at the counters (on a charger)",
    )


def _utf8_output() -> None:
    """A pipe on Windows gets the ANSI code page; write UTF-8 so ‘ and Cyrillic survive."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if not stream.isatty() and (stream.encoding or "").lower() not in ("utf-8", "utf8"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def zones_json(suggestion: dict) -> str:
    """The suggested zones, one zone per line, ready to paste."""
    lines = ["{"]
    keys = list(suggestion)
    for i, key in enumerate(keys):
        cam = suggestion[key]
        lines.append(
            f'  "{key}": {{"name": {json.dumps(cam["name"], ensure_ascii=False)}, '
            f'"role": "{cam["role"]}", "zones": ['
        )
        for j, zone in enumerate(cam["zones"]):
            comma = "," if j < len(cam["zones"]) - 1 else ""
            lines.append("    " + json.dumps(zone, ensure_ascii=False) + comma)
        lines.append("  ]}" + ("," if i < len(keys) - 1 else ""))
    lines.append("}")
    return "\n".join(lines)


COMMANDS = "{pair,nvr,sources,run,status,stop,restart,selftest,speed,setup,devserver}"
BACKGROUND = False  # this process is the box's background program (no window, §14.1)


def _windowless() -> bool:
    """``koz-box.exe`` (PyInstaller's windowed build), or Python started without a console."""
    return sys.stdout is None or Path(sys.executable).stem.lower() == "koz-box"


def _ensure_streams() -> None:
    """A program without a console has no stdout or stderr: print and log into nothing."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115


def main(argv: list[str] | None = None) -> int:
    global BACKGROUND
    BACKGROUND = _windowless() or os.environ.get("KOZ_BACKGROUND") == "1"
    _ensure_streams()
    _utf8_output()
    argv = sys.argv[1:] if argv is None else argv
    if not argv:  # a double-click (the installer's shortcut): set up what is missing, then run
        from .firstrun import first_run

        logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
        return first_run()
    parser = build_parser()
    args = parser.parse_args(argv)
    args.argv = list(argv)
    if args.command not in ("run", "worker"):
        logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
