"""The running box from outside (docs/KOZ.md §14.1, §14.6): ``local.key``, the status page's local
API (``POST /api/stop`` and ``/api/restart`` with ``X-Koz-Local``), starting the box in the
background, and what ``koz-agent status`` says.

``local.key`` is a random key written at the first start into the data folder, readable by that
user only (0600; on Windows the data folder in ``%LOCALAPPDATA%`` is the user's own). A web page
can't read it, can't send the header without asking the status page first (which refuses), and
the status page refuses any request that comes with an ``Origin``: no browser page can stop the
box.
"""

from __future__ import annotations

import contextlib
import os
import secrets
from pathlib import Path

KEY_FILE = "local.key"
HEADER = "X-Koz-Local"


def local_key(root: Path, *, create: bool = False) -> str | None:
    """The box's local key; written first when ``create`` and there is none."""
    path = Path(root) / KEY_FILE
    with contextlib.suppress(FileNotFoundError):
        key = path.read_text(encoding="ascii").strip()
        if key:
            return key
    if not create:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(32)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:  # another start wrote it a moment ago
        return path.read_text(encoding="ascii").strip() or None
    with os.fdopen(fd, "w", encoding="ascii") as fh:
        fh.write(key)
    return key


# --- the running box, from another process -------------------------------------------------

WHY_WORDS = {
    "crash": "xato bilan to‘xtadi (crashed)",
    "hang": "qotib qoldi (hung)",
    "closed": "oynasi yopildi (its window was closed)",
    "shutdown": "Windows o‘chirildi (Windows shut down or the user logged off)",
    "restarted": "kompyuter qayta yondi (the PC started again)",
    "stopped": "to‘xtatildi (stopped)",
    "unknown": "noma’lum sabab (unknown)",
}


def status_url(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def _opener():
    import urllib.request

    return urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never via a proxy


def post(port: int, action: str, key: str | None, timeout: float = 5.0) -> int:
    """``POST /api/<action>`` with the local key; the HTTP status, 0 when nothing answered."""
    import urllib.error
    import urllib.request

    request = urllib.request.Request(
        f"{status_url(port)}/api/{action}", data=b"", method="POST", headers={HEADER: key or ""}
    )
    try:
        with _opener().open(request, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except (OSError, ValueError):
        return 0


def page(port: int, timeout: float = 1.5) -> dict | None:
    """The status page's ``/api/status``, or None while it doesn't answer."""
    import json

    try:
        with _opener().open(f"{status_url(port)}/api/status", timeout=timeout) as response:
            return json.loads(response.read()) if response.status == 200 else None
    except (OSError, ValueError):
        return None


def wait(check, timeout: float, every: float = 0.25) -> bool:
    import time

    deadline = time.monotonic() + timeout
    while True:
        if check():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(every)


def background_command() -> list[str]:
    """The background program (§14.1): ``koz-box.exe run`` beside ``koz-agent.exe``, or this
    Python with the agent's module (``pythonw`` on Windows when there is one)."""
    import sys

    if getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        box = exe.with_name("koz-box.exe" if sys.platform == "win32" else "koz-box")
        return [str(box if box.exists() else exe), "run"]
    python = Path(sys.executable)
    if sys.platform == "win32" and python.with_name("pythonw.exe").exists():
        python = python.with_name("pythonw.exe")
    return [str(python), "-m", "koz_agent", "run"]


def start_background() -> int:
    """Start the box in the background, apart from this console (closing it never stops the
    box), without a window. Returns its process id."""
    import subprocess
    import sys

    command = background_command()
    options: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "env": dict(os.environ, KOZ_BACKGROUND="1"),
        "cwd": str(Path(command[0]).parent) if getattr(sys, "frozen", False) else None,
    }
    if sys.platform == "win32":
        options["creationflags"] = (
            subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
            | subprocess.DETACHED_PROCESS  # type: ignore[attr-defined]
            | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        )
    else:
        options["start_new_session"] = True
    return subprocess.Popen(command, **options).pid


def local_time(at: str | None) -> str:
    """``2026-12-11T08:46:13Z`` → ``2026-12-11 13:46`` in this PC's time zone."""
    from datetime import datetime

    if not at:
        return "?"
    try:
        return (
            datetime.fromisoformat(at.replace("Z", "+00:00"))
            .astimezone()
            .strftime("%Y-%m-%d %H:%M")
        )
    except ValueError:
        return at


def state(root: Path, port: int) -> dict:
    """What ``koz-agent status`` says: whether the box runs, since when, its worker, its last
    stop (from ``runs.jsonl``, so it says it while the box is stopped too)."""
    from .instance import running
    from .supervisor import Mark, RunLog

    up = running(root)
    mark = (Mark(Path(root) / "running.json").read() or {}) if up else {}
    info = page(port) if up else None
    health = (info or {}).get("health") or {}
    last = RunLog(Path(root) / "runs.jsonl").last("end")
    return {
        "running": up,
        "since": mark.get("since"),
        "pid": mark.get("pid"),
        "background": mark.get("background"),
        "answers": info is not None,
        "url": status_url(port),
        "version": (info or {}).get("version"),
        "worker_up_s": health.get("worker_up_s"),
        "restarts": health.get("restarts"),
        "last_stop": None
        if last is None
        else {"at": last.get("at"), "why": last.get("why"), "detail": last.get("detail")},
    }


def _span(seconds: int | None) -> str:
    if seconds is None:
        return "?"
    hours, rest = divmod(int(seconds), 3600)
    return f"{hours} h {rest // 60} min" if hours else f"{rest // 60} min {rest % 60} s"


def state_lines(st: dict) -> list[str]:
    lines = []
    if st["running"]:
        how = " · fonda (in the background)" if st.get("background") else ""
        lines.append(
            f"Ko‘z ishlayapti (Ko‘z is running) · {local_time(st.get('since'))} dan beri (since)"
            f"{how} · pid {st.get('pid') or '?'}"
        )
        if st["answers"]:
            lines.append(
                f"Ishchi jarayon (the worker): {_span(st.get('worker_up_s'))}, "
                f"qayta ishga tushishlar (restarts): {st.get('restarts') or 0}"
            )
            lines.append(f"Holat sahifasi (status page): {st['url']}")
        else:
            lines.append(
                "Holat sahifasi hali javob bermayapti (the status page does not answer yet)."
            )
    else:
        lines.append("Ko‘z ishlamayapti (Ko‘z is not running).")
    last = st.get("last_stop")
    if last:
        why = WHY_WORDS.get(last.get("why") or "", last.get("why") or "?")
        detail = f" — {last['detail']}" if last.get("detail") else ""
        lines.append(f"Oxirgi to‘xtash (last stop): {local_time(last.get('at'))} · {why}{detail}")
    return lines


def end_from_outside(root: Path) -> bool:
    """The box doesn't answer its status page (starting, stuck, or a box before 0.4): end it by
    its process ids, and write the stop down when it couldn't. True when it no longer runs."""
    import signal
    import subprocess
    import sys
    import time

    from .clock import iso
    from .instance import running
    from .supervisor import Mark, RunLog

    marks = Mark(Path(root) / "running.json")
    mark = marks.read() or {}
    pid = mark.get("pid")
    if sys.platform == "win32":
        for target in (pid, mark.get("worker_pid")):
            if target:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(int(target))],
                    capture_output=True,
                    timeout=30,
                    creationflags=subprocess.CREATE_NO_WINDOW,  # type: ignore[attr-defined]
                )
    elif pid:
        with contextlib.suppress(OSError):
            os.kill(int(pid), signal.SIGTERM)  # the supervisor stops in order, and says so
        if not wait(lambda: not running(root), 30):
            with contextlib.suppress(OSError):
                os.kill(int(pid), signal.SIGKILL)
    gone = wait(lambda: not running(root), 15)
    if gone and marks.read() is not None:  # it had no chance to say why: koz-agent stop did it
        runs = RunLog(Path(root) / "runs.jsonl")
        now = iso(time.time())
        runs.append({"at": now, "event": "end", "why": "stopped", "detail": "koz-agent stop"})
        runs.append({"at": now, "event": "down", "why": "stopped"})
        marks.remove()
    return gone


def stop_box(root: Path, port: int, timeout: float = 40.0) -> str:
    """``koz-agent stop``: ``not_running``, ``stopped`` (through the local API), ``ended`` (from
    outside) or ``failed``."""
    from .instance import running

    if not running(root):
        return "not_running"
    if post(port, "stop", local_key(root)) == 202 and wait(lambda: not running(root), timeout):
        return "stopped"
    return "ended" if end_from_outside(root) else "failed"


def restart_box(root: Path, port: int, timeout: float = 60.0) -> str:
    """``koz-agent restart``: ``restarted`` (a new worker answers), ``started`` (it wasn't
    running: started in the background), ``starting`` (started, its page not up yet) or
    ``failed``."""
    from .instance import running

    if running(root):
        before = ((page(port) or {}).get("health") or {}).get("restarts")
        if before is not None and post(port, "restart", local_key(root)) == 202:

            def new_worker() -> bool:
                health = (page(port) or {}).get("health") or {}
                return (health.get("restarts") or 0) > before or not running(root)

            if wait(new_worker, timeout) and running(root):
                return "restarted"
        if running(root) and not end_from_outside(root):
            return "failed"
    start_background()
    return "started" if wait(lambda: page(port) is not None, 30) else "starting"
