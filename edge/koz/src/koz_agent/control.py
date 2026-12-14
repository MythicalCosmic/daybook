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
