"""The local status page at ``http://127.0.0.1:8737`` (localhost only).

- ``/``: the page (uz/ru/en, no CDN); ``?tv=1`` is the full-screen TV view, ``?still=1`` refreshes
  pictures instead of streaming them.
- ``/api/status``: what the page shows, as JSON.
- ``/mjpeg/<key>``: a live MJPEG preview with boxes and zones; ``/frame/<key>.jpg``: one picture.
- ``/local/hello``, ``/local/stream`` and ``/local/heatmap``: the same-PC live view of contract §12
  for a Daybook dashboard open in a browser on this PC.
- ``POST /api/stop`` and ``POST /api/restart`` (§14.6): ``koz-agent stop`` and ``restart``, with
  the header ``X-Koz-Local: <local.key>``; never from a browser (a request with an ``Origin`` is
  refused, and so is the preflight a page would need for the header). 202.

Requests whose ``Host`` is not this machine's loopback are refused, so a web page elsewhere cannot
read the cameras through the browser (DNS rebinding). ``/local/*`` also refuses a browser request
from any origin but the paired Daybook and ``http://127.0.0.1``/``http://localhost`` (§12.1).
"""

from __future__ import annotations

import hmac
import json
import logging
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qs, unquote, urlsplit

from .clock import iso_ms
from .control import HEADER
from .local import PING_S, origin_allowed, parse_stream_query, ping

log = logging.getLogger(__name__)

FAVICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" '
    'rx="9" fill="#0D9488"/><path d="M5 16c3-5.5 7-8 11-8s8 2.5 11 8c-3 5.5-7 8-11 8s-8-2.5-11-8z" '
    'fill="#fff"/><circle cx="16" cy="16" r="4.6" fill="#0D9488"/><circle cx="17.6" cy="14.4" '
    'r="1.5" fill="#fff"/></svg>'
)


def page_html() -> str:
    return resources.files("koz_agent").joinpath("status_page.html").read_text(encoding="utf-8")


class _Server(ThreadingHTTPServer):
    """The status page's server; each turn of its loop is stamped for the heartbeat (§14.1)."""

    daemon_threads = True

    def __init__(self, address, handler, owner: StatusServer) -> None:
        super().__init__(address, handler)
        self.owner = owner

    def service_actions(self) -> None:
        self.owner.turned_at = time.monotonic()


class StatusServer:
    def __init__(
        self,
        agent,
        *,
        host: str = "127.0.0.1",
        port: int = 8737,
        mjpeg_fps: float = 6.0,
        hardware: dict | None = None,
        local_key: str | None = None,
        on_control: Callable[[str], object] | None = None,
    ) -> None:
        self.agent = agent
        self.host = host
        self.port = port
        self.mjpeg_fps = mjpeg_fps
        self.hardware = hardware  # this PC and the detector plan, for /api/status (``run``)
        self.local_key = local_key  # §14.6: the key of POST /api/stop and /api/restart…
        self.on_control = on_control  # …and what they do: ``"stop"`` or ``"restart"``
        self._server: ThreadingHTTPServer | None = None
        self._stop = threading.Event()
        self.turned_at = time.monotonic()

    def start(self) -> int:
        status = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args) -> None:
                return

            def _allowed(self) -> bool:
                host = (self.headers.get("Host") or "").lower()
                name = (
                    host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
                )
                return name in ("127.0.0.1", "localhost", "[::1]")

            def _cors(self) -> dict[str, str]:
                """CORS headers for an allowed browser origin of ``/local/*`` (§12.1)."""
                origin = self.headers.get("Origin")
                if origin is None:
                    return {}
                return {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}

            def _origin_ok(self) -> bool:
                return origin_allowed(self.headers.get("Origin"), status.server_origin())

            def _send(
                self, code: int, body: bytes, content_type: str, headers: dict | None = None
            ) -> None:
                self.send_response(code)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                    "script-src 'self' 'unsafe-inline'; connect-src 'self'",
                )
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def do_HEAD(self) -> None:
                self.do_GET()

            def do_POST(self) -> None:
                """§14.6: stop or restart the box, for ``koz-agent stop`` and ``restart``."""
                length = int(self.headers.get("Content-Length") or 0)
                if 0 < length <= 65536:
                    self.rfile.read(length)
                if not self._allowed():
                    self._send(403, b"forbidden", "text/plain")
                    return
                path = unquote(urlsplit(self.path).path)
                action = {"/api/stop": "stop", "/api/restart": "restart"}.get(path)
                if action is None or status.on_control is None:
                    self._send(404, b"not found", "text/plain")
                    return
                if self.headers.get("Origin") is not None or not status.key_ok(
                    self.headers.get(HEADER)
                ):
                    self._send(403, b"forbidden", "text/plain")  # a web page, or no key
                    return
                body = json.dumps({"ok": True, "action": action}).encode()
                self._send(202, body, "application/json; charset=utf-8")
                threading.Thread(
                    target=status.on_control, args=(action,), name="koz-control", daemon=True
                ).start()

            def do_OPTIONS(self) -> None:
                path = unquote(urlsplit(self.path).path)
                if not self._allowed() or not path.startswith("/local/") or not self._origin_ok():
                    self._send(403, b"forbidden", "text/plain")
                    return
                self.send_response(204)
                for name, value in self._cors().items():
                    self.send_header(name, value)
                self.send_header("Access-Control-Allow-Methods", "GET")
                asked = self.headers.get("Access-Control-Request-Headers")
                if asked:
                    self.send_header("Access-Control-Allow-Headers", asked)
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.send_header("Access-Control-Max-Age", "600")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self) -> None:
                if not self._allowed():
                    self._send(403, b"forbidden", "text/plain")
                    return
                parts = urlsplit(self.path)
                path = unquote(parts.path)
                try:
                    if path.startswith("/local/"):
                        self._local(path, parts.query)
                    elif path in ("/", "/index.html"):
                        self._send(200, page_html().encode("utf-8"), "text/html; charset=utf-8")
                    elif path == "/api/status":
                        data = status.agent.status()
                        if status.hardware:
                            data["hardware"] = status.hardware
                        body = json.dumps(data, ensure_ascii=False).encode()
                        self._send(200, body, "application/json; charset=utf-8")
                    elif path == "/favicon.svg":
                        self._send(200, FAVICON.encode(), "image/svg+xml")
                    elif path.startswith("/frame/") and path.endswith(".jpg"):
                        jpeg = status.agent.preview_jpeg(path[len("/frame/") : -4])
                        if jpeg is None:
                            self._send(404, b"no picture yet", "text/plain")
                        else:
                            self._send(200, jpeg, "image/jpeg")
                    elif path.startswith("/mjpeg/"):
                        self._mjpeg(path[len("/mjpeg/") :])
                    else:
                        self._send(404, b"not found", "text/plain")
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    return

            # --- §12: the same-PC live view -------------------------------------------------

            def _local(self, path: str, query: str) -> None:
                if not self._origin_ok():
                    self._send(403, b"forbidden origin", "text/plain")
                    return
                cors = self._cors()
                agent = status.agent
                if path == "/local/hello":
                    body = json.dumps(agent.hello(), ensure_ascii=False).encode()
                    self._send(200, body, "application/json; charset=utf-8", cors)
                elif path == "/local/heatmap":
                    key = (parse_qs(query).get("key") or [""])[0]
                    heat = agent.heatmap(key)
                    if heat is None:
                        self._send(404, b"no such camera", "text/plain", cors)
                    else:
                        body = json.dumps(heat).encode()
                        self._send(200, body, "application/json; charset=utf-8", cors)
                elif path == "/local/stream":
                    self._stream(query, cors)
                else:
                    self._send(404, b"not found", "text/plain", cors)

            def _stream(self, query: str, cors: dict) -> None:
                agent = status.agent
                hub = agent.hub
                keys, fps, width = parse_stream_query(query, agent.cams)
                predict = (parse_qs(query).get("predict") or ["0"])[0] in ("1", "true")
                self.send_response(200)
                for name, value in cors.items():
                    self.send_header(name, value)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                if self.command == "HEAD":
                    return
                period = 1.0 / fps
                sent: dict[str, tuple] = {}
                due = dict.fromkeys(keys, 0.0)
                sid = hub.subscribe(keys, fps)
                last_write = time.monotonic()
                version = hub.version
                try:
                    while not status._stop.is_set():
                        now = time.monotonic()
                        wrote = False
                        for key in keys:
                            if now < due[key]:
                                continue
                            state = agent.live_state(key, predict=predict)
                            item = hub.message(key, width, state)
                            if item is None or sent.get(key) == item[0]:
                                continue
                            self.wfile.write(item[1])
                            sent[key] = item[0]
                            # keep the rhythm, never bank up turns after a pause
                            due[key] = max(due[key] + period, now + period * 0.5)
                            wrote = True
                        if wrote:
                            last_write = now
                        elif now - last_write >= PING_S:
                            self.wfile.write(ping(iso_ms(agent.clock.time())))
                            last_write = now
                        soonest = min(due.values(), default=now + 0.25) - time.monotonic()
                        version = hub.wait(version, min(0.05, max(0.005, soonest)))
                finally:
                    hub.unsubscribe(sid)

            def _mjpeg(self, key: str) -> None:
                if key not in status.agent.cams:
                    self._send(404, b"no such camera", "text/plain")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=kozframe")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                period = 1.0 / status.mjpeg_fps
                still, still_at = None, 0.0
                while not status._stop.is_set():
                    started = time.monotonic()
                    # A closed camera (§14.7) shows its last snapshot, sent again only when it
                    # changes (or every 10 s), instead of opening its stream for this page.
                    shown = status.agent.still_of(key)
                    if shown is not None and shown is still and started - still_at < 10.0:
                        status._stop.wait(0.5)
                        continue
                    jpeg = shown if shown is not None else status.agent.preview_jpeg(key)
                    if shown is not None:
                        still, still_at = shown, started
                    if jpeg:
                        self.wfile.write(
                            b"--kozframe\r\nContent-Type: image/jpeg\r\nContent-Length: "
                            + str(len(jpeg)).encode()
                            + b"\r\n\r\n"
                            + jpeg
                            + b"\r\n"
                        )
                        self.wfile.flush()
                    status._stop.wait(max(0.02, period - (time.monotonic() - started)))

        self._server = _Server((self.host, self.port), Handler, self)
        self.port = self._server.server_address[1]
        self.turned_at = time.monotonic()
        threading.Thread(
            target=self._server.serve_forever, args=(0.5,), name="status-page", daemon=True
        ).start()
        log.info("status page on http://%s:%d", self.host, self.port)
        return self.port

    def key_ok(self, given: str | None) -> bool:
        if not self.local_key or not given:
            return False
        return hmac.compare_digest(given.strip().encode(), self.local_key.encode())

    def loop_turns(self) -> dict[str, float]:
        """For the heartbeat: when the status page's loop last turned."""
        return {"status-page": self.turned_at} if self._server is not None else {}

    def server_origin(self) -> str | None:
        client = getattr(self.agent, "client", None)
        return client.base_url if client is not None else None

    def stop(self) -> None:
        self._stop.set()
        self.agent.hub.notify()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
