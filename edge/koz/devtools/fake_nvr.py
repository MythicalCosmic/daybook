"""A fake Hikvision NVR for trying the Ko‘z box with many channels, without any real device.

    uv run python devtools/fake_nvr.py prepare --out DIR [--channels 24] [--seconds 60] [--hevc 3,7]
    uv run python devtools/fake_nvr.py serve --videos DIR --mediamtx PATH [--channels 24]
        [--http-port 8081] [--rtsp-port 8554] [--user admin] [--password …]
        [--no-channel-list] [--dead 5,9]

- **ISAPI** over HTTP with digest auth, like an NVR: the InputProxy channel list and its status,
  System/time (UTC+5), a channel's picture. Five wrong logins lock the account for 30 minutes, as
  Hikvision's do, so a box that retried a wrong password would show up at once.
- **RTSP** through MediaMTX (MIT, a separate binary: never in this repo):
  ``/Streaming/Channels/<ch>01`` (main, 960×540) and ``<ch>02`` (sub, 640×360), each a looped
  video of the generated scene (``prepare`` renders them once), published on demand with
  ``ffmpeg -c copy``, digest auth.
- ``--no-channel-list``: the channel list answers 404 (try ``koz-agent nvr set --channels``).
  ``--dead 5,9``: those channels never stream and show offline.

The user and password are made up for this fake; never type a real NVR's here. Everything listens
on 127.0.0.1 only. Playback (``/Streaming/tracks``) is not faked.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DEFAULT_PASSWORD = "fake-nvr-only-123"  # made up for the fake; not any real device's
REALM = "Fake DS-7632NI-K2"
LOCK_AFTER = 5
LOCK_S = 30 * 60
FPS = 15
NS = "http://www.hikvision.com/ver20/XMLSchema"
XML_HEAD = '<?xml version="1.0" encoding="UTF-8"?>'
UNAUTHORIZED = b"<ResponseStatus><statusString>Unauthorized</statusString></ResponseStatus>"
INVALID = b"<ResponseStatus><statusString>Invalid Operation</statusString></ResponseStatus>"


# --- prepare: the videos ---------------------------------------------------------------------


def _ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def prepare(
    out: Path,
    channels: int,
    seconds: float,
    hevc: set[int],
    scene_name: str,
    *,
    threads: int = 2,
    skip_existing: bool = False,
) -> None:
    from koz_agent.scene import WORLD_SEED_STEP, WORLD_TIME_STEP_S, Scene, sim_cameras

    out.mkdir(parents=True, exist_ok=True)
    ffmpeg = _ffmpeg()
    cams = sim_cameras(channels)
    worlds: dict[int, Scene] = {}
    begin = time.time()
    names = {}
    for ch, cam in enumerate(cams, start=1):
        names[ch] = cam.name
        if cam.world not in worlds:
            worlds[cam.world] = Scene(
                scene_name, 1 + cam.world * WORLD_SEED_STEP, begin - cam.world * WORLD_TIME_STEP_S
            )
        scene = worlds[cam.world]
        if skip_existing and all(_playable(out / f"ch{ch}-{n}.mp4") for n in (1, 2)):
            print(f"channel {ch:2d} {cam.name:<10} kept", flush=True)
            continue
        codec = (
            ["-c:v", "libx265", "-x265-params", "log-level=error"]
            if ch in hevc
            else [
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
            ]
        )
        common = [
            "-g",
            str(FPS),
            "-bf",
            "0",
            "-pix_fmt",
            "yuv420p",
            "-threads",
            str(threads),
            *codec,
        ]
        cmd = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "960x540", "-r", str(FPS), "-i", "-",
            "-filter_complex", "[0:v]split=2[main][s];[s]scale=640:360[sub]",
            "-map", "[main]", *common, "-b:v", "1500k", str(out / f"ch{ch}-1.mp4"),
            "-map", "[sub]", *common, "-b:v", "500k", str(out / f"ch{ch}-2.mp4"),
        ]  # fmt: skip
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        assert proc.stdin is not None
        frames = int(seconds * FPS)
        for i in range(frames):
            image, _truth = scene.frame_view(cam.view, cam.name, begin + i / FPS)
            proc.stdin.write(image.tobytes())
        proc.stdin.close()
        if proc.wait() != 0:
            raise SystemExit(f"ffmpeg failed for channel {ch}")
        kind = "H.265" if ch in hevc else "H.264"
        print(f"channel {ch:2d} {cam.name:<10} {kind}: {frames} frames", flush=True)
    (out / "channels.json").write_text(
        json.dumps({"channels": channels, "names": names, "hevc": sorted(hevc)}, indent=1),
        encoding="utf-8",
    )


def _playable(path: Path) -> bool:
    if not path.exists() or path.stat().st_size < 1000:
        return False
    import cv2

    cap = cv2.VideoCapture(str(path))
    ok = cap.isOpened() and cap.get(cv2.CAP_PROP_FRAME_COUNT) > 0
    cap.release()
    return bool(ok)


# --- serve: ISAPI with digest auth -----------------------------------------------------------


def _md5(text: str) -> str:
    return hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()


def _parse_digest(header: str) -> dict[str, str]:
    out: dict[str, str] = {}
    body = header[len("Digest ") :] if header.startswith("Digest ") else ""
    for part in _split_params(body):
        key, _, value = part.partition("=")
        out[key.strip().lower()] = value.strip().strip('"')
    return out


def _split_params(text: str) -> list[str]:
    parts, current, quoted = [], [], False
    for char in text:
        if char == '"':
            quoted = not quoted
        if char == "," and not quoted:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    if current:
        parts.append("".join(current))
    return [p for p in (s.strip() for s in parts) if p]


class FakeIsapi:
    def __init__(
        self, channels: int, names: dict, user: str, password: str, *, listing: bool, dead: set
    ) -> None:
        self.channels = channels
        self.names = names
        self.user = user
        self.password = password
        self.listing = listing
        self.dead = dead
        self.failed = 0
        self.locked_until = 0.0
        self.nonces: set[str] = set()
        self.pictures: dict[int, bytes] = {}
        self.lock = threading.Lock()
        self.log: list[str] = []
        self.http_port = 80
        self.rtsp_port = 554

    def check(self, method: str, header: str | None) -> str:
        """'ok', 'challenge' (no credentials yet) or 'denied' (wrong or locked)."""
        with self.lock:
            if time.time() < self.locked_until:
                return "denied"
            if not header or not header.startswith("Digest "):
                return "challenge"
            p = _parse_digest(header)
            ha1 = _md5(f"{p.get('username', '')}:{REALM}:{self.password}")
            ha2 = _md5(f"{method}:{p.get('uri', '')}")
            want = _md5(
                f"{ha1}:{p.get('nonce', '')}:{p.get('nc', '')}:{p.get('cnonce', '')}:"
                f"{p.get('qop', '')}:{ha2}"
            )
            ok = (
                p.get("username") == self.user
                and p.get("nonce") in self.nonces
                and secrets.compare_digest(want, p.get("response", ""))
            )
            if ok:
                self.failed = 0
                return "ok"
            self.failed += 1
            self.log.append(f"{time.strftime('%H:%M:%S')} wrong login #{self.failed}")
            if self.failed >= LOCK_AFTER:
                self.locked_until = time.time() + LOCK_S
                self.log.append(f"{time.strftime('%H:%M:%S')} account locked for 30 minutes")
            return "denied"

    def challenge(self) -> str:
        nonce = secrets.token_hex(16)
        with self.lock:
            self.nonces.add(nonce)
        return f'Digest realm="{REALM}", qop="auth", nonce="{nonce}", algorithm=MD5'

    def channel_list(self) -> bytes:
        items = "".join(
            f'<InputProxyChannel version="2.0" xmlns="{NS}"><id>{ch}</id>'
            f"<name>{self.names.get(str(ch)) or self.names.get(ch) or f'IPCamera {ch:02d}'}</name>"
            "<sourceInputPortDescriptor><proxyProtocol>HIKVISION</proxyProtocol>"
            "<addressingFormatType>ipaddress</addressingFormatType>"
            f"<ipAddress>192.168.254.{ch + 1}</ipAddress><managePortNo>8000</managePortNo>"
            "<srcInputPort>1</srcInputPort><userName>admin</userName>"
            "<streamType>auto</streamType></sourceInputPortDescriptor></InputProxyChannel>"
            for ch in range(1, self.channels + 1)
        )
        head = f'{XML_HEAD}<InputProxyChannelList version="2.0" xmlns="{NS}">'
        return (head + items + "</InputProxyChannelList>").encode()

    def channel_status(self) -> bytes:
        items = "".join(
            f'<InputProxyChannelStatus version="2.0" xmlns="{NS}"><id>{ch}</id>'
            f"<online>{'false' if ch in self.dead else 'true'}</online></InputProxyChannelStatus>"
            for ch in range(1, self.channels + 1)
        )
        head = f'{XML_HEAD}<InputProxyChannelStatusList version="2.0" xmlns="{NS}">'
        return (head + items + "</InputProxyChannelStatusList>").encode()

    def admin_accesses(self) -> bytes:
        items = "".join(
            f"<AdminAccessProtocol><id>{i}</id><enabled>true</enabled><protocol>{name}</protocol>"
            f"<portNo>{port}</portNo></AdminAccessProtocol>"
            for i, (name, port) in enumerate(
                (
                    ("HTTP", self.http_port),
                    ("HTTPS", 443),
                    ("DEV_MANAGE", 8000),
                    ("RTSP", self.rtsp_port),
                ),
                start=1,
            )
        )
        head = f'{XML_HEAD}<AdminAccessProtocolList version="2.0" xmlns="{NS}">'
        return (head + items + "</AdminAccessProtocolList>").encode()

    @staticmethod
    def system_time() -> bytes:
        local = datetime.now().astimezone().isoformat(timespec="seconds")
        xml = (
            f'<?xml version="1.0" encoding="UTF-8"?><Time version="2.0" xmlns="{NS}">'
            f"<timeMode>NTP</timeMode><localTime>{local}</localTime>"
            "<timeZone>CST-5:00:00</timeZone></Time>"
        )
        return xml.encode()


def _picture(videos: Path, ch: int) -> bytes | None:
    import cv2

    cap = cv2.VideoCapture(str(videos / f"ch{ch}-1.mp4"))
    ok, image = cap.read()
    cap.release()
    if not ok:
        return None
    ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return buf.tobytes() if ok else None


def serve_isapi(isapi: FakeIsapi, videos: Path, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args) -> None:
            return

        def _reply(self, code: int, body: bytes = b"", kind: str = "application/xml") -> None:
            self.send_response(code)
            if code == 401:
                self.send_header("WWW-Authenticate", isapi.challenge())
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            verdict = isapi.check("GET", self.headers.get("Authorization"))
            if verdict != "ok":
                self._reply(401, UNAUTHORIZED)
                return
            path = self.path.split("?", 1)[0]
            if path == "/ISAPI/ContentMgmt/InputProxy/channels":
                if not isapi.listing:
                    self._reply(404, INVALID)
                else:
                    self._reply(200, isapi.channel_list())
            elif path == "/ISAPI/ContentMgmt/InputProxy/channels/status":
                self._reply(200, isapi.channel_status())
            elif path == "/ISAPI/System/time":
                self._reply(200, isapi.system_time())
            elif path == "/ISAPI/Security/adminAccesses":
                self._reply(200, isapi.admin_accesses())
            elif path.startswith("/ISAPI/Streaming/channels/") and path.endswith("/picture"):
                stream = path.split("/")[-2]
                ch = int(stream[:-2]) if stream.isdigit() and len(stream) >= 3 else 0
                if not 1 <= ch <= isapi.channels or ch in isapi.dead:
                    self._reply(404)
                    return
                if ch not in isapi.pictures:
                    isapi.pictures[ch] = _picture(videos, ch) or b""
                self._reply(200, isapi.pictures[ch], "image/jpeg")
            else:
                self._reply(404)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name="fake-isapi", daemon=True).start()
    return server


# --- serve: RTSP through MediaMTX ------------------------------------------------------------


def mediamtx_config(videos: Path, rtsp_port: int, user: str, password: str, dead: set[int]) -> str:
    publisher = secrets.token_hex(8)
    ffmpeg = _ffmpeg()
    on_demand = (
        f"{ffmpeg} -hide_banner -loglevel error -re -stream_loop -1 "
        f"-i {videos}/ch$G1-$G2.mp4 -c copy -f rtsp -rtsp_transport tcp "
        f"rtsp://publisher:{publisher}@127.0.0.1:$RTSP_PORT/$MTX_PATH"
    )
    lines = [
        "logLevel: warn",
        "api: false",
        "metrics: false",
        "pprof: false",
        "playback: false",
        "rtmp: false",
        "hls: false",
        "webrtc: false",
        "srt: false",
        "rtsp: true",
        "rtspTransports: [tcp]",
        f"rtspAddress: 127.0.0.1:{rtsp_port}",
        "rtspAuthMethods: [digest]",
        "authMethod: internal",
        "authInternalUsers:",
        "  - user: publisher",
        f"    pass: {publisher}",
        "    ips: ['127.0.0.1']",
        "    permissions: [{action: publish}]",
        f"  - user: {json.dumps(user)}",
        f"    pass: {json.dumps(password)}",
        "    permissions: [{action: read}]",
        "paths:",
    ]
    for ch in sorted(dead):
        lines += [f"  Streaming/Channels/{ch}01: {{}}", f"  Streaming/Channels/{ch}02: {{}}"]
    lines += [
        "  '~^Streaming/Channels/([0-9]+)0([12])$':",
        f"    runOnDemand: {json.dumps(on_demand)}",
        "    runOnDemandRestart: true",
        "    runOnDemandCloseAfter: 10s",
    ]
    return "\n".join(lines) + "\n"


def serve(args) -> int:
    videos = Path(args.videos).resolve()
    meta = json.loads((videos / "channels.json").read_text(encoding="utf-8"))
    channels = min(args.channels, int(meta["channels"]))
    dead = {int(x) for x in args.dead.split(",") if x.strip()} if args.dead else set()
    isapi = FakeIsapi(
        channels,
        meta["names"],
        args.user,
        args.password,
        listing=not args.no_channel_list,
        dead=dead,
    )
    isapi.http_port, isapi.rtsp_port = args.http_port, args.rtsp_port
    server = serve_isapi(isapi, videos, args.http_port)
    work = videos / "run"
    work.mkdir(exist_ok=True)
    config = work / "mediamtx.yml"
    config.write_text(
        mediamtx_config(videos, args.rtsp_port, args.user, args.password, dead), encoding="utf-8"
    )
    # its working folder: MediaMTX writes a certificate of its own there (auto.key, auto.crt)
    mtx = subprocess.Popen([args.mediamtx, str(config)], cwd=work)
    print(
        f"Fake NVR: ISAPI http://127.0.0.1:{args.http_port}  RTSP rtsp://127.0.0.1:{args.rtsp_port}"
        f"  {channels} channels (dead: {sorted(dead) or 'none'}, channel list: "
        f"{'on' if isapi.listing else 'off'})",
        flush=True,
    )
    print(
        f"Try: koz-agent nvr set 127.0.0.1 --port {args.http_port} --rtsp-port {args.rtsp_port} "
        f"--user {args.user}   (password: {args.password})",
        flush=True,
    )
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_a: stop.set())
    shown = 0
    try:
        while not stop.wait(1.0):
            while shown < len(isapi.log):
                print("ISAPI:", isapi.log[shown], flush=True)
                shown += 1
            if mtx.poll() is not None and not args.keep_going:
                print("MediaMTX stopped", flush=True)
                break
            if args.duration and time.monotonic() - START > args.duration:
                break
    except KeyboardInterrupt:
        pass
    mtx.terminate()
    try:
        mtx.wait(timeout=5)
    except subprocess.TimeoutExpired:
        mtx.kill()
    server.shutdown()
    return 0


START = time.monotonic()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fake_nvr", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare", help="render the channels' videos once")
    p.add_argument("--out", required=True)
    p.add_argument("--channels", type=int, default=24)
    p.add_argument("--seconds", type=float, default=60.0)
    p.add_argument("--hevc", default="", help="channels encoded as H.265, e.g. 3,7")
    p.add_argument("--scene", default="demo")
    p.add_argument("--threads", type=int, default=2, help="ffmpeg threads (the laptop runs hot)")
    p.add_argument("--skip-existing", action="store_true", help="keep channels already made")
    s = sub.add_parser("serve", help="ISAPI and RTSP on 127.0.0.1")
    s.add_argument("--videos", required=True)
    s.add_argument("--mediamtx", required=True, help="the mediamtx binary")
    s.add_argument("--channels", type=int, default=24)
    s.add_argument("--http-port", type=int, default=8081)
    s.add_argument("--rtsp-port", type=int, default=8554)
    s.add_argument("--user", default="admin")
    s.add_argument("--password", default=DEFAULT_PASSWORD)
    s.add_argument("--no-channel-list", action="store_true")
    s.add_argument("--dead", default="", help="channels that never stream, e.g. 5,9")
    s.add_argument("--keep-going", action="store_true", help="stay up if MediaMTX stops")
    s.add_argument("--duration", type=float, default=0, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.cmd == "prepare":
        hevc = {int(x) for x in args.hevc.split(",") if x.strip()}
        prepare(
            Path(args.out),
            args.channels,
            args.seconds,
            hevc,
            args.scene,
            threads=args.threads,
            skip_existing=args.skip_existing,
        )
        return 0
    return serve(args)


if __name__ == "__main__":
    sys.exit(main())
