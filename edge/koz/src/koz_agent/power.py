"""What the box asks of the operating system to keep running and to know why it stopped
(docs/KOZ.md §14.2, §14.4). Every Windows call goes through ``ctypes`` and is guarded, so the
same code runs (and does nothing) on Linux.

- ``boot_clock``: seconds since the PC started, sleep included (Windows ``GetTickCount64``, Linux
  ``CLOCK_BOOTTIME``): the supervisor's 1-second clock, whose gaps are the PC's pauses.
- ``boot_info``: when the PC started (wall clock) and, on Linux, the kernel's id of this boot: a
  ``running`` mark left with another boot means the PC started again.
- ``KeepAwake``: ``SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)`` while the box
  runs, as a video player does: the screen may still turn off, and the lid or the sleep button
  still sleep the PC. No power setting of Windows is changed.
- ``on_console_event``: Ctrl+C, Ctrl+Break and closing the console window (``closed``), log off
  and shut down (``shutdown``) of a console ``run``.
- ``watch_session_end``: a hidden window that hears Windows shutting down, restarting or the user
  logging off (``WM_ENDSESSION``), for the windowless program too.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
CTRL_C, CTRL_BREAK, CTRL_CLOSE, CTRL_LOGOFF, CTRL_SHUTDOWN = 0, 1, 2, 5, 6
WM_QUERYENDSESSION, WM_ENDSESSION = 0x0011, 0x0016
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_KEEP: list = []  # ctypes callbacks that must outlive the call that registered them
_KERNEL32: list = []


def _kernel32():
    if not _KERNEL32:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32.GetTickCount64.restype = ctypes.c_ulonglong
        kernel32.GetTickCount64.argtypes = []
        kernel32.SetThreadExecutionState.restype = ctypes.c_uint32
        kernel32.SetThreadExecutionState.argtypes = [ctypes.c_uint32]
        kernel32.GetConsoleWindow.restype = ctypes.c_void_p
        kernel32.GetConsoleWindow.argtypes = []
        _KERNEL32.append(kernel32)
    return _KERNEL32[0]


def boot_clock() -> float:
    """Seconds since the PC started, time asleep included."""
    if sys.platform == "win32":
        return _kernel32().GetTickCount64() / 1000.0
    clock = getattr(time, "CLOCK_BOOTTIME", None)
    if clock is not None:
        with contextlib.suppress(OSError):
            return time.clock_gettime(clock)
    return time.monotonic()


def boot_info() -> tuple[float, str | None]:
    """(when this PC started, epoch seconds; the kernel's id of this boot, Linux only)."""
    if sys.platform == "win32":
        return round(time.time() - boot_clock(), 1), None
    boot_id = None
    with contextlib.suppress(OSError):
        boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip() or None
    with contextlib.suppress(OSError, ValueError), open("/proc/stat", encoding="ascii") as fh:
        for line in fh:
            if line.startswith("btime "):
                return float(line.split()[1]), boot_id
    return round(time.time() - boot_clock(), 1), boot_id


def has_console() -> bool:
    """Whether this process has a console window (Windows; elsewhere: a terminal on stdin)."""
    if sys.platform == "win32":
        try:
            return bool(_kernel32().GetConsoleWindow())
        except OSError:
            return False
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


class KeepAwake:
    """The PC stays awake while the box runs (§14.2). Asked, refreshed and given back from one
    thread (the supervisor's), as Windows ties the request to the thread that made it."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = bool(enabled) and sys.platform == "win32"
        self.held = False

    def hold(self) -> bool:
        """Ask (again; the supervisor does it every minute). True while Windows grants it."""
        if not self.enabled:
            return False
        try:
            state = _kernel32().SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
            self.held = bool(state)  # 0: refused
        except OSError as exc:
            log.warning("cannot keep the PC awake: %s", exc)
            self.held = False
        return self.held

    def release(self) -> None:
        if not self.held:
            return
        with contextlib.suppress(OSError):
            _kernel32().SetThreadExecutionState(ES_CONTINUOUS)
        self.held = False


def on_console_event(
    callback: Callable[[str], None], wait: Callable[[float], object] | None = None
) -> bool:
    """Windows: ``callback("closed")`` on Ctrl+C, Ctrl+Break or the console window closing,
    ``callback("shutdown")`` on log off or shut down. For the ones after which Windows ends the
    process (closing, log off, shut down), the handler then waits up to 4 s (``wait``) so the
    supervisor can write down why. True when the handler is in place."""
    if sys.platform != "win32":
        return False
    routine_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint32)  # type: ignore[attr-defined]

    def handler(event: int) -> int:
        why = "shutdown" if event in (CTRL_LOGOFF, CTRL_SHUTDOWN) else "closed"
        with contextlib.suppress(Exception):
            callback(why)
        if event in (CTRL_CLOSE, CTRL_LOGOFF, CTRL_SHUTDOWN) and wait is not None:
            with contextlib.suppress(Exception):
                wait(4.0)
        return 1  # handled: no KeyboardInterrupt, the supervisor stops in order

    routine = routine_type(handler)
    _KEEP.append(routine)
    try:
        kernel32 = _kernel32()
        kernel32.SetConsoleCtrlHandler.argtypes = [routine_type, ctypes.c_int]
        kernel32.SetConsoleCtrlHandler.restype = ctypes.c_int
        return bool(kernel32.SetConsoleCtrlHandler(routine, 1))
    except OSError as exc:
        log.warning("cannot watch the console: %s", exc)
        return False


def watch_session_end(
    callback: Callable[[str], None], wait: Callable[[float], object] | None = None
) -> bool:
    """Windows: ``callback("shutdown")`` when Windows shuts down, restarts or the user logs off.
    A hidden top-level window on a thread of its own hears ``WM_ENDSESSION`` (a console handler
    no longer gets log off and shut down in a process that loaded user32, nor does a program
    without a console). True when the window was made."""
    if sys.platform != "win32":
        return False
    ready = threading.Event()
    made: list[bool] = []
    thread = threading.Thread(
        target=_session_window, args=(callback, wait, ready, made), name="koz-session", daemon=True
    )
    thread.start()
    ready.wait(5.0)
    return bool(made and made[0])


def _session_window(callback, wait, ready: threading.Event, made: list[bool]) -> None:
    try:
        from ctypes import wintypes as w

        user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32 = _kernel32()
        lresult = ctypes.c_ssize_t
        wndproc_type = ctypes.WINFUNCTYPE(lresult, w.HWND, w.UINT, w.WPARAM, w.LPARAM)  # type: ignore[attr-defined]
        user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        user32.DefWindowProcW.restype = lresult

        def proc(hwnd, msg, wparam, lparam):
            if msg == WM_QUERYENDSESSION:
                return 1  # it may end: the box never holds Windows up
            if msg == WM_ENDSESSION:
                if wparam:
                    with contextlib.suppress(Exception):
                        callback("shutdown")
                    if wait is not None:
                        with contextlib.suppress(Exception):
                            wait(4.0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        wndproc = wndproc_type(proc)
        _KEEP.append(wndproc)

        class WndClass(ctypes.Structure):
            _fields_ = [
                ("style", w.UINT),
                ("lpfnWndProc", wndproc_type),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", w.HINSTANCE),
                ("hIcon", w.HICON),
                ("hCursor", w.HANDLE),
                ("hbrBackground", w.HBRUSH),
                ("lpszMenuName", w.LPCWSTR),
                ("lpszClassName", w.LPCWSTR),
            ]

        kernel32.GetModuleHandleW.restype = w.HMODULE
        kernel32.GetModuleHandleW.argtypes = [w.LPCWSTR]
        user32.RegisterClassW.argtypes = [ctypes.POINTER(WndClass)]
        user32.RegisterClassW.restype = w.ATOM
        user32.CreateWindowExW.argtypes = [
            w.DWORD,
            w.LPCWSTR,
            w.LPCWSTR,
            w.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            w.HWND,
            w.HMENU,
            w.HINSTANCE,
            w.LPVOID,
        ]
        user32.CreateWindowExW.restype = w.HWND
        user32.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
        user32.GetMessageW.restype = w.BOOL
        user32.TranslateMessage.argtypes = [ctypes.POINTER(w.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(w.MSG)]
        user32.DispatchMessageW.restype = lresult

        instance = kernel32.GetModuleHandleW(None)
        wc = WndClass()
        wc.lpfnWndProc = wndproc
        wc.hInstance = instance
        wc.lpszClassName = "DaybookKozSession"
        if not user32.RegisterClassW(ctypes.byref(wc)):
            made.append(False)
            return
        hwnd = user32.CreateWindowExW(
            0, wc.lpszClassName, "Daybook Koz", 0, 0, 0, 0, 0, None, None, instance, None
        )
        made.append(bool(hwnd))
        ready.set()
        if not hwnd:
            return
        msg = w.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    except Exception as exc:  # the box runs on without it; only a shutdown goes unexplained
        log.warning("cannot watch for Windows shutting down: %s", exc)
        made.append(False)
    finally:
        ready.set()


def system_stopping() -> bool:
    """Linux: whether systemd is shutting the PC down (a SIGTERM then means ``shutdown``)."""
    exe = shutil.which("systemctl")
    if not exe:
        return False
    try:
        said = subprocess.run(
            [exe, "is-system-running"], capture_output=True, text=True, timeout=3
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return False
    return said == "stopping"
