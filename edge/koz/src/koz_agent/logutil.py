"""Logging that never shows a secret: passwords in URLs, bearer tokens and Ko‘z tokens are masked
in every log line, whatever logger wrote it."""

from __future__ import annotations

import logging
import logging.handlers
import re
import sys
from pathlib import Path

_URL_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s@]+@")
_BEARER = re.compile(r"(?i)(bearer\s+)\S+")
_KOZ_TOKEN = re.compile(r"koz_[A-Za-z0-9_-]{8,}")
_PASSWORD_KV = re.compile(r"(?i)(password|passwd|pwd)(\s*[=:]\s*)\S+")


def mask_url(url: str) -> str:
    """``rtsp://admin:secret@192.168.0.250:554/…`` → ``rtsp://***@192.168.0.250:554/…``."""
    return _URL_USERINFO.sub(r"\1***@", url)


def redact(text: str) -> str:
    text = _URL_USERINFO.sub(r"\1***@", text)
    text = _BEARER.sub(r"\1***", text)
    text = _KOZ_TOKEN.sub("koz_***", text)
    return _PASSWORD_KV.sub(r"\1\2***", text)


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # a broken format string: keep it as it is
            return True
        cleaned = redact(message)
        if cleaned != message or record.args:
            record.msg = cleaned
            record.args = None
        return True


LOG_NAME = "koz.log"  # in the data folder's logs/ (§14.1)
LOG_BYTES = 5_000_000
LOG_BACKUPS = 4  # 5 files of 5 MB


class AppendFileHandler(logging.Handler):
    """Each record appended to the file, which is opened and closed for it: the supervisor
    writes the worker's log without holding it open (Windows can't rotate a file held open)."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = Path(path)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:
            self.handleError(record)


def setup_logging(log_dir: Path | None = None, *, verbose: bool = False, shared: bool = False):
    """The console (when there is one) and ``logs/koz.log``. ``shared``: this process (the
    supervisor) writes the file without holding it open; the worker rotates it."""
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    for handler in list(root.handlers):
        root.removeHandler(handler)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    if sys.stderr is not None:
        console = logging.StreamHandler()
        console.setFormatter(fmt)
        console.addFilter(RedactingFilter())
        root.addHandler(console)
    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        if shared:
            file_handler: logging.Handler = AppendFileHandler(log_dir / LOG_NAME)
        else:
            file_handler = logging.handlers.RotatingFileHandler(
                log_dir / LOG_NAME, maxBytes=LOG_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
            )
        file_handler.setFormatter(fmt)
        file_handler.addFilter(RedactingFilter())
        root.addHandler(file_handler)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
