"""One box at a time (docs/KOZ.md §14.1): one ``run`` per user and data folder.

A lock on ``run.lock`` in the data folder (``msvcrt.locking`` on Windows, ``flock`` elsewhere),
which the operating system lets go when the process ends however it ends; on Windows also a
named mutex, ``Local\\DaybookKozBox`` (for another data folder, as ``KOZ_HOME`` gives tests and a
second box, the folder's own name after it). The Task Scheduler starts ``run`` every 5 minutes:
while one runs, the new one finds the lock taken and ends at once.
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import sys
from pathlib import Path

ERROR_ALREADY_EXISTS = 183
MUTEX = "Local\\DaybookKozBox"


def mutex_name(folder: Path) -> str:
    from .paths import default_data_dir

    folder = Path(folder).resolve()
    if folder == default_data_dir().resolve():
        return MUTEX
    digest = hashlib.sha256(str(folder).lower().encode()).hexdigest()[:12]
    return f"{MUTEX}-{digest}"


class InstanceLock:
    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.path = self.folder / "run.lock"
        self._file = None
        self._mutex = None

    def acquire(self) -> bool:
        """True when this process is now the only box of this data folder."""
        self.folder.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")  # noqa: SIM115 (held for the life of the box)
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        if sys.platform == "win32" and not self._take_mutex():
            self._unlock(handle)
            handle.close()
            return False
        self._file = handle
        return True

    def _take_mutex(self) -> bool:
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
            mutex = kernel32.CreateMutexW(None, 0, mutex_name(self.folder))
            already = ctypes.get_last_error() == ERROR_ALREADY_EXISTS  # type: ignore[attr-defined]
        except OSError:
            return True  # the lock file alone still holds
        if not mutex:
            return True
        if already:
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle(mutex)
            return False
        self._mutex = mutex
        return True

    @staticmethod
    def _unlock(handle) -> None:
        with contextlib.suppress(OSError):
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def release(self) -> None:
        if self._file is not None:
            self._unlock(self._file)
            self._file.close()
            self._file = None
        if self._mutex is not None:
            with contextlib.suppress(OSError):
                kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
                kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
                kernel32.CloseHandle(self._mutex)
            self._mutex = None

    def __enter__(self) -> InstanceLock:
        return self

    def __exit__(self, *_exc) -> None:
        self.release()


def running(folder: Path) -> bool:
    """Whether a box holds this data folder's lock now (it is tried and let go at once)."""
    lock = InstanceLock(folder)
    if not Path(lock.path).exists():
        return False
    handle = None
    try:
        handle = open(lock.path, "a+b")  # noqa: SIM115
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    finally:
        if handle is not None:
            InstanceLock._unlock(handle)
            handle.close()
    return False
