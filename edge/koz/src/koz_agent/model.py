"""The YOLOX models (Apache-2.0), fetched on first use from Megvii's official release and checked
against a pinned SHA-256. They live in the agent's data folder and are never committed. The
Windows installer ships them (packaging/windows): a file in a bundled folder with the pinned
SHA-256 is used as it is, nothing downloaded.

- ``tiny`` (YOLOX-tiny, 416×416): the CPU's model, about 33 ms a picture on an i5-13420H.
- ``s`` (YOLOX-s, 640×640): finds smaller and half-hidden people; on a GPU for many cameras, or at
  the counters (§12.4).
- ``m`` (YOLOX-m, 640×640): the most accurate, for few cameras on a GPU, or the counters (about
  34 pictures a second on an RTX 3050).
"""

from __future__ import annotations

import hashlib
import logging
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from .paths import models_dir

log = logging.getLogger(__name__)

RELEASE = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/"


@dataclass(frozen=True)
class ModelSpec:
    name: str  # "tiny", "s" or "m"
    label: str
    file: str
    sha256: str
    size: tuple[int, int]  # input (height, width)

    @property
    def url(self) -> str:
        return RELEASE + self.file


MODELS: dict[str, ModelSpec] = {
    # Observed on 2026-11-23 (20,219,662 bytes; input "images" 1×3×416×416, output 1×3549×85).
    "tiny": ModelSpec(
        "tiny",
        "YOLOX-tiny",
        "yolox_tiny.onnx",
        "427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7",
        (416, 416),
    ),
    # Observed on 2026-11-30 (35,858,002 bytes; input 1×3×640×640, output 1×8400×85).
    "s": ModelSpec(
        "s",
        "YOLOX-s",
        "yolox_s.onnx",
        "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063",
        (640, 640),
    ),
    # Observed on 2026-12-03 (101,259,744 bytes; input 1×3×640×640, output 1×8400×85).
    "m": ModelSpec(
        "m",
        "YOLOX-m",
        "yolox_m.onnx",
        "21ff6cfdeb53b013bac2249599e55f00bff3cfdfdab37ed7a4620818c1d15b3f",
        (640, 640),
    ),
}

MODEL_URL = MODELS["tiny"].url
MODEL_FILE = MODELS["tiny"].file
MODEL_SHA256 = MODELS["tiny"].sha256


class ModelError(RuntimeError):
    pass


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def model_file(root: Path | None = None, name: str = "tiny") -> Path:
    return models_dir(root) / MODELS[name].file


def bundled_dirs() -> list[Path]:
    """Folders that may hold models shipped with the program, in this order: ``KOZ_BUNDLED_MODELS``,
    then, in a frozen build (PyInstaller), ``models`` next to the exe and in its own folder."""
    folders = []
    if os.environ.get("KOZ_BUNDLED_MODELS"):
        folders.append(Path(os.environ["KOZ_BUNDLED_MODELS"]))
    if getattr(sys, "frozen", False):
        folders.append(Path(sys.executable).resolve().parent / "models")
        if getattr(sys, "_MEIPASS", None):
            folders.append(Path(sys._MEIPASS) / "models")
    return folders


def bundled_model(name: str = "tiny", expected: str | None = None) -> Path | None:
    """A shipped copy of the model with the pinned SHA-256, or None."""
    spec = MODELS[name]
    want = spec.sha256 if expected is None else expected
    if not want:
        return None
    for folder in bundled_dirs():
        path = folder / spec.file
        try:
            if path.is_file():
                if sha256_of(path) == want:
                    return path
                log.warning("%s does not match its checksum; not using it", path)
        except OSError:
            continue
    return None


def ensure_model(
    root: Path | None = None,
    *,
    download: bool = True,
    expected: str | None = None,
    transport: httpx.BaseTransport | None = None,
    progress: Callable[[int, int | None], None] | None = None,
    name: str = "tiny",
) -> Path:
    """The model's path: a shipped copy (``bundled_dirs``) with the pinned SHA-256 when there is
    one, else the data folder's, downloading it when missing. A file there whose SHA-256 differs
    from the pinned one is deleted and fetched again; a download that does not match is refused."""
    spec = MODELS[name]
    want = spec.sha256 if expected is None else expected
    shipped = bundled_model(name, want)
    if shipped is not None:
        return shipped
    path = model_file(root, name)
    if path.exists():
        if not want or sha256_of(path) == want:
            return path
        log.warning("the model file does not match its checksum; fetching it again")
        path.unlink()
    if not download:
        raise ModelError(f"the model is missing: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    digest = hashlib.sha256()
    log.info("downloading the %s model from %s", spec.label, spec.url)
    with (
        httpx.Client(transport=transport, follow_redirects=True, timeout=60.0) as client,
        client.stream("GET", spec.url) as response,
    ):
        if response.status_code != 200:
            raise ModelError(f"model download failed: HTTP {response.status_code}")
        total = int(response.headers.get("content-length") or 0) or None
        done = 0
        with part.open("wb") as fh:
            for chunk in response.iter_bytes(1 << 16):
                fh.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    got = digest.hexdigest()
    if want and got != want:
        part.unlink(missing_ok=True)
        raise ModelError(f"the downloaded model has SHA-256 {got}, expected {want}")
    os.replace(part, path)
    return path
