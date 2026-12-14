"""Person detectors: ``yolox`` (YOLOX-tiny, -s or -m on ONNX Runtime: on the CPU, on an NVIDIA GPU
through CUDA, or on any DirectX 12 GPU through DirectML on Windows) and ``sim`` (the generated
scene's true boxes).

``plan_detectors`` picks the device: ``auto`` tries CUDA, then DirectML, then the CPU, among the
execution providers this ONNX Runtime build has, and keeps the first on which a test picture works
(logged either way); ``cuda`` and ``dml`` insist; ``cpu`` never asks. A GPU that fails later, while
running, hands its detector to the CPU for the rest of the run: the box never stops for it.

YOLOX-tiny takes 416×416 (YOLOX-s 640×640): the frame is resized keeping its ratio into the
top-left corner of a canvas filled with 114, kept BGR and float32 0–255 with no mean/std (the
current YOLOX preprocessing; ``legacy_norm`` switches to the old RGB, /255, mean/std one), NCHW.
The output (1, 3549, 85) (8400 rows for 640) is decoded on the grids of strides 8, 16 and
32: ``xy = (xy + grid) * stride``, ``wh = exp(wh) * stride``; score = objectness × the person
class (0), kept from 0.35, then NMS at IoU 0.45 and scaled back to the frame.
"""

from __future__ import annotations

import contextlib
import io
import logging
import re
import statistics
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from .frames import Detection, Frame
from .hardware import ENGINES

log = logging.getLogger(__name__)

INPUT_SIZE = (416, 416)  # (height, width)
STRIDES = (8, 16, 32)
PERSON = 0
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


class Detector(Protocol):
    name: str

    def detect(self, frame: Frame) -> list[Detection]: ...


class SimDetector:
    """Returns the scene's exact boxes; for frames from anything else, nothing."""

    name = "sim"
    last_ms = 0.0

    def detect(self, frame: Frame) -> list[Detection]:
        return list(frame.truth or [])


def preprocess(
    image: np.ndarray, size: tuple[int, int] = INPUT_SIZE, *, legacy_norm: bool = False
) -> tuple[np.ndarray, float]:
    """BGR frame → (1, 3, H, W) float32 tensor and the resize ratio."""
    h, w = image.shape[:2]
    ratio = min(size[0] / h, size[1] / w)
    nh, nw = int(h * ratio), int(w * ratio)
    canvas = np.full((size[0], size[1], 3), 114, np.uint8)
    resized = cv2.resize(image, (nw, nh), interpolation=cv2.INTER_LINEAR)
    canvas[:nh, :nw] = resized
    tensor = canvas.astype(np.float32)
    if legacy_norm:
        tensor = (tensor[:, :, ::-1] / 255.0 - MEAN) / STD
    tensor = np.ascontiguousarray(tensor.transpose(2, 0, 1)[None], dtype=np.float32)
    return tensor, ratio


@lru_cache(maxsize=4)
def grids(size: tuple[int, int] = INPUT_SIZE, strides: tuple[int, ...] = STRIDES):
    """The (N, 2) grid offsets and (N, 1) strides of every output row, in output order."""
    all_grids, all_strides = [], []
    for stride in strides:
        hs, ws = size[0] // stride, size[1] // stride
        xv, yv = np.meshgrid(np.arange(ws), np.arange(hs))
        all_grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
        all_strides.append(np.full((hs * ws, 1), stride))
    return (
        np.concatenate(all_grids).astype(np.float32),
        np.concatenate(all_strides).astype(np.float32),
    )


def decode(raw: np.ndarray, size: tuple[int, int] = INPUT_SIZE) -> np.ndarray:
    """Raw output (1, N, 85) or (N, 85) → boxes as centre/size in input pixels (a copy)."""
    out = np.array(raw, dtype=np.float32, copy=True).reshape(-1, raw.shape[-1])
    grid, stride = grids(size)
    if out.shape[0] != grid.shape[0]:
        raise ValueError(f"expected {grid.shape[0]} rows for {size}, got {out.shape[0]}")
    out[:, :2] = (out[:, :2] + grid) * stride
    out[:, 2:4] = np.exp(out[:, 2:4]) * stride
    return out


def nms(boxes: np.ndarray, scores: np.ndarray, iou_threshold: float) -> list[int]:
    """Greedy non-maximum suppression on (N, 4) x1 y1 x2 y2 boxes; indices kept, best first."""
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = np.maximum(0, x2 - x1) * np.maximum(0, y2 - y1)
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size:
        i = int(order[0])
        keep.append(i)
        rest = order[1:]
        xx1 = np.maximum(x1[i], x1[rest])
        yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest])
        yy2 = np.minimum(y2[i], y2[rest])
        inter = np.maximum(0, xx2 - xx1) * np.maximum(0, yy2 - yy1)
        iou = inter / np.maximum(areas[i] + areas[rest] - inter, 1e-9)
        order = rest[iou <= iou_threshold]
    return keep


def postprocess(
    raw: np.ndarray,
    ratio: float,
    frame_w: int,
    frame_h: int,
    *,
    size: tuple[int, int] = INPUT_SIZE,
    score_threshold: float = 0.35,
    nms_threshold: float = 0.45,
) -> list[Detection]:
    pred = decode(raw, size)
    scores = pred[:, 4] * pred[:, 5 + PERSON]
    keep = scores >= score_threshold
    if not keep.any():
        return []
    pred, scores = pred[keep], scores[keep]
    boxes = np.empty((pred.shape[0], 4), np.float32)
    boxes[:, 0] = pred[:, 0] - pred[:, 2] / 2
    boxes[:, 1] = pred[:, 1] - pred[:, 3] / 2
    boxes[:, 2] = pred[:, 0] + pred[:, 2] / 2
    boxes[:, 3] = pred[:, 1] + pred[:, 3] / 2
    boxes /= ratio
    boxes[:, [0, 2]] = boxes[:, [0, 2]].clip(0, frame_w)
    boxes[:, [1, 3]] = boxes[:, [1, 3]].clip(0, frame_h)
    result = []
    for i in nms(boxes, scores, nms_threshold):
        x1, y1, x2, y2 = (float(v) for v in boxes[i])
        if x2 - x1 >= 2 and y2 - y1 >= 2:
            result.append(Detection((x1, y1, x2, y2), float(scores[i])))
    return result


class DetectorError(RuntimeError):
    pass


DEVICES = ("auto", "cpu", "cuda", "dml")
PROVIDERS = {"cuda": "CUDAExecutionProvider", "dml": "DmlExecutionProvider"}
INSTALL = {"cuda": "the gpu group, onnxruntime-gpu", "dml": "the dml group, onnxruntime-directml"}


def available_providers() -> list[str]:
    try:
        import onnxruntime as ort

        return list(ort.get_available_providers())
    except Exception:  # no ONNX Runtime, or a broken one: the CPU's own error says why later
        return []


def cuda_available() -> bool:
    """Whether this ONNX Runtime build has the CUDA provider (``onnxruntime-gpu``). It says
    nothing about a working GPU: ``plan_detectors`` tries a picture to know."""
    return PROVIDERS["cuda"] in available_providers()


def dml_available() -> bool:
    """Whether this ONNX Runtime build has the DirectML provider (``onnxruntime-directml``, on
    Windows). Again nothing about a working GPU."""
    return PROVIDERS["dml"] in available_providers()


def dml_adapters():
    """DirectML's hardware adapters on this PC (DXGI's order is its ``device_id``)."""
    from .hardware import dml_adapters as adapters

    return adapters()


def ort_reason(text: str) -> str:
    """ONNX Runtime's reason for a provider that did not start, without its build path and
    addresses. DirectML fails the Windows way (``…dml_provider_factory.cc(520)\\…pyd!00007FF…:
    (caller: …) Exception(1) tid(1f4) 887A0004 The specified device interface or feature level is
    not supported on this system.``): that is the HRESULT and its message."""
    text = " ".join(text.replace("*", " ").split())
    core = re.search(r"EP Error:? (.*?) (?:when )?using \[", text)
    text = core.group(1) if core else text
    failed = re.search(
        r"\btid\([0-9a-fA-F]+\) ([0-9A-F]{8}) (.+?)(?: (?:Msg|CallContext):\[|$)", text
    )
    if failed:
        return f"{failed.group(2).strip()} (0x{failed.group(1)})"
    return re.sub(r"^\S+\.(?:cc|cpp|h)\(\d+\)\S*:?\s*", "", text)


_PRELOADED: list[bool] = []


def _quiet(ort) -> None:
    # The GPU providers warn about the few shape nodes ONNX Runtime keeps on the CPU on purpose
    # (and ORT 1.32 "No registered plugin EP device found" for the classic CUDA provider, which
    # still runs every node on the GPU, checked with its profiler): errors only.
    ort.set_default_logger_severity(3)


def _preload_cuda(ort) -> None:
    """Load NVIDIA's CUDA and cuDNN libraries from their pip wheels, once (ORT ≥ 1.21)."""
    if _PRELOADED:
        return
    _PRELOADED.append(True)
    _quiet(ort)
    preload = getattr(ort, "preload_dlls", None)
    if preload is None:
        return
    try:
        preload()
    except Exception as exc:  # the system's own CUDA may still work
        log.warning("could not preload the CUDA libraries: %s", exc)


FALLBACK_RATE = 6.0  # pictures a second a detector moved from a failed GPU to the CPU may take


class YoloxDetector:
    name = "yolox"

    def __init__(
        self,
        model_path: Path | str,
        *,
        intra_threads: int = 2,
        inter_threads: int = 1,
        score_threshold: float = 0.35,
        nms_threshold: float = 0.45,
        legacy_norm: bool = False,
        device: str = "cpu",
        label: str = "YOLOX-tiny",
        device_id: int = 0,
    ) -> None:
        import onnxruntime as ort

        if device not in ("cpu", "cuda", "dml"):
            raise ValueError(f"device is cpu, cuda or dml, not {device!r}")
        self.model_path = str(model_path)
        self.threads = (intra_threads, inter_threads)
        self.device_id = device_id
        self.session = self._session(ort, device)
        self.device = device
        self.failed_gpu: str | None = None  # the GPU this detector left for the CPU, and why
        self._switch = threading.Lock()
        self._next_run = 0.0
        self.label = label
        model_input = self.session.get_inputs()[0]
        self.input_name = model_input.name
        shape = model_input.shape
        h = shape[2] if isinstance(shape[2], int) else INPUT_SIZE[0]
        w = shape[3] if isinstance(shape[3], int) else INPUT_SIZE[1]
        self.size = (int(h), int(w))
        self.score_threshold = score_threshold
        self.nms_threshold = nms_threshold
        self.legacy_norm = legacy_norm
        self.last_ms = 0.0

    def _session(self, ort, device: str):
        options = ort.SessionOptions()
        options.intra_op_num_threads, options.inter_op_num_threads = self.threads
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        providers: list = ["CPUExecutionProvider"]
        if device in PROVIDERS and PROVIDERS[device] not in available_providers():
            raise DetectorError(
                f"this ONNX Runtime has no {ENGINES[device]} provider ({INSTALL[device]})"
            )
        if device == "cuda":
            _preload_cuda(ort)
            cuda = {"device_id": self.device_id, "arena_extend_strategy": "kSameAsRequested"}
            providers = [(PROVIDERS["cuda"], cuda), "CPUExecutionProvider"]
        elif device == "dml":
            _quiet(ort)
            # DirectML plans its own memory and runs one node at a time (ONNX Runtime's docs);
            # one caller per session, which the pool keeps.
            options.enable_mem_pattern = False
            providers = [(PROVIDERS["dml"], {"device_id": self.device_id}), "CPUExecutionProvider"]
        said = io.StringIO()
        with contextlib.redirect_stdout(said):  # ONNX Runtime prints its own fallback to the CPU
            session = ort.InferenceSession(self.model_path, options, providers=providers)
        if device in PROVIDERS:
            if session.get_providers()[0] != PROVIDERS[device]:
                log.debug("ONNX Runtime on %s: %s", device, said.getvalue().strip())
                why = ort_reason(said.getvalue())
                raise DetectorError(
                    f"the {ENGINES[device]} provider did not start" + (f": {why}" if why else "")
                )
            # A provider failing while running raises here, and this detector moves to the CPU
            # itself (``_to_cpu``), instead of ONNX Runtime doing it unseen at full speed.
            session.disable_fallback()
        return session

    def _to_cpu(self, exc: Exception):
        """The GPU failed while running (a driver reset, a lost device): this detector runs on the
        CPU from now on, at most ``FALLBACK_RATE`` pictures a second, and says so once."""
        import onnxruntime as ort

        with self._switch:
            if self.device != "cpu":
                engine = ENGINES[self.device]
                log.error(
                    "%s on %s failed (%s); it runs on the CPU from now on (restart Ko‘z to try the "
                    "GPU again)",
                    self.label,
                    engine,
                    exc,
                )
                self.session = self._session(ort, "cpu")
                self.failed_gpu = f"{engine}: {exc}"
                self.device = "cpu"
        return self.session

    def detect(self, frame: Frame) -> list[Detection]:
        return self.detect_image(frame.image)

    def detect_image(self, image: np.ndarray) -> list[Detection]:
        if self.failed_gpu:  # keep the CPU quiet: its budget was the GPU's
            wait = self._next_run - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
            self._next_run = time.perf_counter() + 1.0 / FALLBACK_RATE
        started = time.perf_counter()
        tensor, ratio = preprocess(image, self.size, legacy_norm=self.legacy_norm)
        feed = {self.input_name: tensor}
        try:
            raw = self.session.run(None, feed)[0]
        except Exception as exc:
            if self.device == "cpu":
                raise
            raw = self._to_cpu(exc).run(None, feed)[0]
        h, w = image.shape[:2]
        result = postprocess(
            raw,
            ratio,
            w,
            h,
            size=self.size,
            score_threshold=self.score_threshold,
            nms_threshold=self.nms_threshold,
        )
        self.last_ms = (time.perf_counter() - started) * 1000.0
        return result

    @property
    def full_name(self) -> str:
        """For the status page and §12.1, e.g. ``yolox-s``."""
        return self.label.lower()

    def benchmark(self, image: np.ndarray, runs: int = 10, warmup: int = 2) -> float:
        """Median milliseconds per frame (preprocess + inference + decode)."""
        for _ in range(warmup):
            self.detect_image(image)
        times = []
        for _ in range(runs):
            self.detect_image(image)
            times.append(self.last_ms)
        return statistics.median(times)

    def throughput(self, image: np.ndarray, *, threads: int, seconds: float = 1.5) -> float:
        """Pictures a second with ``threads`` callers at once (the analysis workers)."""
        self.detect_image(image)
        done = [0]
        lock = threading.Lock()
        stop_at = time.perf_counter() + seconds

        def work() -> None:
            while time.perf_counter() < stop_at:
                self.detect_image(image)
                with lock:
                    done[0] += 1

        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=threads) as pool:
            for _ in range(threads):
                pool.submit(work)
        return done[0] / max(1e-6, time.perf_counter() - started)


class DetectorPool:
    """Detectors shared by the analysis workers (one ONNX session each): every picture goes to the
    first free one, in order, so a GPU session works first and CPU helpers take the overflow."""

    name = "yolox"

    def __init__(self, detectors: list[YoloxDetector]) -> None:
        if not detectors:
            raise ValueError("a pool needs at least one detector")
        self.detectors = detectors
        self._busy = [False] * len(detectors)
        self._cond = threading.Condition()
        self.counts = [0] * len(detectors)
        self.last_ms = 0.0

    @property
    def size(self) -> int:
        return len(self.detectors)

    @property
    def device(self) -> str:
        return self.detectors[0].device

    @property
    def label(self) -> str:
        return self.detectors[0].label

    @property
    def full_name(self) -> str:
        return self.detectors[0].full_name

    def detect(self, frame: Frame) -> list[Detection]:
        return self.detect_image(frame.image)

    def detect_image(self, image: np.ndarray) -> list[Detection]:
        with self._cond:
            while True:
                index = next((i for i, busy in enumerate(self._busy) if not busy), None)
                if index is not None:
                    self._busy[index] = True
                    break
                self._cond.wait()
        try:
            result = self.detectors[index].detect_image(image)
            self.last_ms = self.detectors[index].last_ms
            self.counts[index] += 1
            return result
        finally:
            with self._cond:
                self._busy[index] = False
                self._cond.notify()


@dataclass
class DetectorPlan:
    pool: DetectorPool
    budget: float  # analyses a second, for all cameras, that this pool keeps up with
    measured: dict[str, float]  # pictures a second per device and model, as measured here
    note: str
    precise: DetectorPool | None = None  # a more accurate model for the counter cameras
    precise_cost: float = 1.0  # one precise analysis in the main model's analyses
    engine: str = "cpu"  # where the main model runs: cpu, cuda or dml
    adapter: str | None = None  # the GPU's name, when this PC says it
    device_id: int = 0  # the GPU's number for its provider
    cameras: int = 0  # the cameras the plan was made for…
    analysis_fps: float = 2.0  # …each analysed this often
    tried: list[str] = field(default_factory=list)  # GPU engines that did not work here, and why
    model: str = "auto"  # what was asked; only ``auto`` is chosen again for other cameras
    main: str = "tiny"  # the main model (tiny, s or m)…
    precise_name: str | None = None  # …and the counters' one
    helpers: list = field(default_factory=list)  # CPU sessions of YOLOX-tiny beside the main one
    loaded: dict = field(default_factory=dict, repr=False)  # the sessions in use, by model
    load: Callable[[str], YoloxDetector] | None = field(default=None, repr=False)  # another one

    @property
    def need(self) -> float:
        """Analyses a second the cameras ask for, at least the CPU's quiet ``MIN_BUDGET``."""
        return max(MIN_BUDGET, self.cameras * self.analysis_fps)

    @property
    def headroom(self) -> float:
        """The share of a model's measured rate the plan counts on (§12.4)."""
        return CPU_HEADROOM if self.engine == "cpu" else HEADROOM

    def rates(self) -> dict[str, float]:
        """Pictures a second per model on the main engine, least accurate first."""
        return {
            name: self.measured[f"{self.engine}-{name}"]
            for name in ORDER
            if f"{self.engine}-{name}" in self.measured
        }


ORDER = ("tiny", "s", "m")  # least to most accurate: COCO AP 32.8, 40.5 and 46.9
MIN_BUDGET = 6.0  # analyses a second: the least any plan asks for (and the CPU's, unmeasured)
HEADROOM = 0.8  # on a GPU a model keeps up when 80 % of its measured rate covers the need
# On the CPU 60 %, since the CPU also decodes the streams (0.4); its budget never goes below 4.
CPU_HEADROOM = 0.6
CPU_MIN_BUDGET = 4.0
PRECISE_MIN = 6.0  # pictures a second the counters' model must reach beside the main one
GPU_MIN = 6.0  # a GPU slower than this at YOLOX-tiny is no better than the CPU's quiet budget
# The box keeps faint detections too: they only continue someone already tracked (tracker.py),
# so a person half hidden in a queue keeps their box, id and wait.
FAINT_SCORE = 0.15
CPU_THREADS = 2  # ONNX Runtime threads per CPU session (at most 4: the laptop runs hot)


def _rate(detector: YoloxDetector, seconds: float = 1.0) -> float:
    return detector.throughput(np.zeros((360, 640, 3), np.uint8), threads=1, seconds=seconds)


def _short(exc: BaseException) -> str:
    text = " ".join(str(exc).split()) or type(exc).__name__
    return text if len(text) <= 160 else text[:157] + "…"


def gpu_name(engine: str, device_id: int = 0) -> str | None:
    """The GPU's name for the report, when this PC says it."""
    try:
        from .hardware import detect

        return detect().adapter(engine, device_id)
    except Exception:  # the name is a nicety
        return None


def choose_models(
    rates: dict[str, float], need: float, headroom: float = HEADROOM
) -> tuple[str, str | None]:
    """``model="auto"`` (§12.4), from the pictures a second each loaded model ran here.

    The main model is the most accurate one (m, then s, then tiny) that keeps up with ``need``
    analyses a second at ``headroom`` of its rate (80 % on a GPU, 60 % on the CPU); when none
    does, YOLOX-tiny. The counters get the next more accurate loaded model that runs at least
    ``PRECISE_MIN`` a second, or none.
    """
    loaded = [name for name in ORDER if name in rates]
    if not loaded:
        raise ValueError("no model was measured")
    main = next((n for n in reversed(loaded) if rates[n] * headroom >= need), loaded[0])
    above = loaded[loaded.index(main) + 1 :]
    precise = next((n for n in above if rates[n] >= PRECISE_MIN), None)
    return main, precise


def plan_budget(engine: str, measured: dict[str, float], main: str, helpers: int = 0) -> float:
    """Analyses a second for all cameras (§12.4): 80 % of the main model's measured rate on a
    GPU (with its CPU helpers), 60 % on the CPU and at least 4; 6 when nothing was measured."""
    rate = measured.get(f"{engine}-{main}", 0.0)
    if engine == "cpu":
        if not rate:
            return MIN_BUDGET
        return float(max(CPU_MIN_BUDGET, round(rate * (1 + helpers) * CPU_HEADROOM)))
    total = rate + helpers * measured.get(f"cpu-{main}", 0.0)
    return float(max(MIN_BUDGET, round(total * HEADROOM)))


def _open_gpu(make, name: str, engine: str, measure: bool) -> tuple[YoloxDetector, float, int]:
    """The first model's session on a GPU engine, its rate (0 when not measured) and its device
    number. DirectML tries each hardware adapter, at most two (an integrated GPU and a discrete
    one), and keeps the faster."""
    if engine != "dml":
        detector = make(name, engine)
        return detector, _rate(detector) if measure else 0.0, 0
    ids = [gpu.index for gpu in dml_adapters()][:2] or [0, 1]
    best: tuple[YoloxDetector, float, int] | None = None
    errors = []
    for device_id in ids:
        try:
            detector = make(name, "dml", device_id)
            rate = _rate(detector) if measure else 0.0
        except Exception as exc:
            errors.append(f"adapter {device_id}: {_short(exc)}")
            continue
        log.info("DirectML adapter %d (%s): %.0f/s", device_id, gpu_name("dml", device_id), rate)
        if best is None or rate > best[1]:
            best = (detector, rate, device_id)
        if not measure:
            break
    if best is None:
        raise DetectorError("; ".join(errors) or "no adapter")
    return best


def plan_detectors(
    model_for: Callable[[str], Path],
    *,
    device: str = "auto",
    model: str = "auto",
    legacy_norm: bool = False,
    cpu_helpers: int | None = None,
    measure: bool = True,
    cameras: int = 0,
    analysis_fps: float = 2.0,
) -> DetectorPlan:
    """The detectors for ``run`` (§12.4), measured on this PC for ``cameras`` cameras (the enabled
    ones) each analysed ``analysis_fps`` times a second.

    - The engine: ``cuda``, ``dml``, or ``auto``, which tries CUDA, then DirectML, then the CPU;
      a GPU is the first on which the first model runs a test picture; DirectML on a PC with two
      adapters (an integrated GPU and a discrete one) measures both and keeps the faster. ``auto``
      falls back to the CPU when no GPU works, or when it runs YOLOX-tiny under ``GPU_MIN`` a
      second. ``cpu`` never asks a GPU.
    - ``model="auto"`` knows the PC: it loads and measures YOLOX-tiny and -s (and -m on a GPU, or
      on a CPU that runs -s for every camera; m only when its file can be had) and
      ``choose_models`` takes, for the ``max(6, cameras × analysis_fps)`` analyses a second the
      cameras need, the most accurate model that keeps up on every camera (80 % of its rate on a
      GPU, 60 % on the CPU, which also decodes the streams) and the next more accurate one for the
      counters (its cost counted in the budget). ``replan`` chooses again for another number of
      cameras. When YOLOX-tiny is chosen, ``cpu_helpers`` CPU sessions of it take the overflow
      (none by default: on the i5-13420H a helper adds about a quarter more and heats the CPU past
      90 °C). One session per device and model: several callers on one GPU session were measured
      slower than one.
    - ``max`` (a laptop on its charger): YOLOX-s on every camera and YOLOX-m, the most accurate,
      on the counter cameras (YOLOX-s there when YOLOX-m is missing or too slow); on the CPU,
      YOLOX-tiny. ``tiny`` and ``s``: that model alone.
    - The budget: ``plan_budget``.
    """
    if device not in DEVICES:
        raise ValueError(f"device is auto, cpu, cuda or dml, not {device!r}")
    if model not in ("auto", "tiny", "s", "max"):
        raise ValueError(f"model is auto, tiny, s or max, not {model!r}")
    from .model import MODELS

    def make(name: str, dev: str, device_id: int = 0) -> YoloxDetector:
        spec = MODELS[name]
        detector = YoloxDetector(
            model_for(name),
            device=dev,
            device_id=device_id,
            label=spec.label,
            legacy_norm=legacy_norm,
            intra_threads=CPU_THREADS,
            score_threshold=FAINT_SCORE,
        )
        detector.detect_image(np.zeros((360, 640, 3), np.uint8))  # it really runs
        return detector

    first = {"auto": "tiny", "max": "s"}.get(model, model)
    asked = {"cameras": max(0, int(cameras)), "analysis_fps": float(analysis_fps)}
    need = max(MIN_BUDGET, asked["cameras"] * asked["analysis_fps"])
    measured: dict[str, float] = {}
    tried: list[str] = []
    gpu: dict[str, YoloxDetector] = {}
    engine, device_id = "cpu", 0
    engines = ("cuda", "dml") if device == "auto" else () if device == "cpu" else (device,)
    for dev in engines:
        if not (cuda_available() if dev == "cuda" else dml_available()):
            if device == dev:
                raise DetectorError(
                    f"this ONNX Runtime has no {ENGINES[dev]} provider (install {INSTALL[dev]})"
                )
            continue
        try:
            detector, rate, number = _open_gpu(make, first, dev, measure)
        except Exception as exc:
            if device == dev:
                raise DetectorError(f"the GPU cannot run the detector: {exc}") from exc
            # expected on a PC without that GPU; the plan's report says it too (``tried``)
            log.info("%s cannot run the detector (%s); trying the next", ENGINES[dev], exc)
            tried.append(f"{ENGINES[dev]} failed: {_short(exc)}")
            continue
        if measure:
            measured[f"{dev}-{first}"] = rate
        if device == "auto" and model == "auto" and measure and rate < GPU_MIN:
            log.warning("%s runs YOLOX-tiny only %.1f times a second: the CPU", ENGINES[dev], rate)
            tried.append(f"{ENGINES[dev]} too slow: {rate:.1f}/s")
            continue
        gpu[first], engine, device_id = detector, dev, number
        break

    sessions = gpu
    if not gpu:
        if model == "max":
            first = "tiny"  # the CPU keeps its quiet model whatever was asked for the GPU
        sessions = {first: make(first, "cpu")}
        if measure:  # 0.4: the CPU is measured too (it was a fixed 6 a second)
            try:
                measured[f"cpu-{first}"] = _rate(sessions[first])
            except Exception as exc:  # unmeasured: the quiet budget of 6 a second
                log.warning("could not measure %s on the CPU (%s)", MODELS[first].label, exc)
    rates = {first: measured[f"{engine}-{first}"]} if f"{engine}-{first}" in measured else {}

    def load(extra: str, *, optional: bool = False) -> None:
        try:
            sessions[extra] = make(extra, engine, device_id)
            if measure:
                rates[extra] = measured[f"{engine}-{extra}"] = _rate(sessions[extra])
        except Exception as exc:  # missing or failing: the plan goes on without it
            sessions.pop(extra, None)
            say = log.info if optional else log.warning
            say("%s cannot run on %s (%s)", MODELS[extra].label, ENGINES[engine], _short(exc))

    headroom = HEADROOM if gpu else CPU_HEADROOM
    name, precise_name = first, None
    if model == "auto" and rates:
        load("s")
        if gpu:
            load("m", optional=True)  # 101 MB: a box that cannot fetch it goes on without it
        name, precise_name = choose_models(rates, need, headroom)
        if not gpu and name == "s":  # a CPU strong enough for YOLOX-s everywhere: try m
            load("m", optional=True)
            name, precise_name = choose_models(rates, need, headroom)
    elif model == "max" and gpu:
        load("m")
        if "m" in sessions and rates.get("m", 0.0) >= PRECISE_MIN:
            # The most accurate model where the queue is: 46.9 COCO AP against 40.5.
            precise_name = "m"
    helpers = []
    if name == "tiny" or not gpu:  # CPU sessions of the main model take the overflow
        helpers = [make(name, "cpu") for _ in range(max(0, cpu_helpers or 0))]
        if helpers and measure and gpu:
            measured[f"cpu-{name}"] = _rate(helpers[0])
    return _plan(
        engine=engine,
        device_id=device_id,
        adapter=gpu_name(engine, device_id) if gpu else None,
        sessions=sessions,
        main=name,
        precise_name=precise_name,
        helpers=helpers,
        measured=measured,
        tried=tried,
        model=model,
        load=lambda extra: make(extra, engine, device_id),
        asked=asked,
    )


def _plan(
    *,
    engine: str,
    device_id: int,
    adapter: str | None,
    sessions: dict,
    main: str,
    precise_name: str | None,
    helpers: list,
    measured: dict[str, float],
    tried: list[str],
    model: str,
    load,
    asked: dict,
) -> DetectorPlan:
    from .model import MODELS

    where = "the CPU" if engine == "cpu" else ENGINES[engine]
    note = f"{MODELS[main].label} on {where}"
    if helpers and engine == "cpu":
        note += f" ×{1 + len(helpers)}"
    elif helpers:
        note += f" + {len(helpers)} CPU helper{'s' if len(helpers) > 1 else ''}"
    precise, cost = None, 1.0
    if precise_name is not None:
        # In the crowd at a counter a more accurate model finds more people (YOLOX-s about a
        # third more than tiny on a pharmacy's stills): it takes the counter cameras, its cost
        # counted in the budget.
        precise = DetectorPool([sessions[precise_name]])
        main_rate = measured.get(f"{engine}-{main}")
        precise_rate = measured.get(f"{engine}-{precise_name}")
        cost = main_rate / precise_rate if main_rate and precise_rate else 1.0
        note += f", {MODELS[precise_name].label} for the counters"
    log.info("detector: %s (%s)", note, _rates(measured))
    in_use = {n: sessions[n] for n in (main, precise_name) if n is not None}  # others let go
    return DetectorPlan(
        DetectorPool([sessions[main], *helpers]),
        plan_budget(engine, measured, main, len(helpers)),
        measured,
        note,
        precise,
        cost,
        engine=engine,
        adapter=adapter,
        device_id=device_id,
        tried=tried,
        model=model,
        main=main,
        precise_name=precise_name,
        helpers=helpers,
        loaded=in_use,
        load=load,
        **asked,
    )


def replan(plan: DetectorPlan, cameras: int) -> DetectorPlan:
    """The plan for another number of enabled cameras (§12.4): the same measurements, the models
    chosen again (``auto`` only), a model not loaded yet loaded now. ``plan`` itself when the
    number is the same; the same models for the new number when the choice stays (or a model can't
    be loaded)."""
    cameras = max(0, int(cameras))
    if cameras == plan.cameras:
        return plan
    again = replace(plan, cameras=cameras)
    rates = plan.rates()
    if plan.model != "auto" or not rates or plan.load is None:
        return again
    main, precise_name = choose_models(rates, again.need, plan.headroom)
    if (main, precise_name) == (plan.main, plan.precise_name):
        return again
    sessions = dict(plan.loaded)
    try:
        for name in (main, precise_name):
            if name is not None and name not in sessions:
                sessions[name] = plan.load(name)
    except Exception as exc:
        log.warning("cannot load another model (%s); keeping %s", _short(exc), plan.note)
        return again
    return _plan(
        engine=plan.engine,
        device_id=plan.device_id,
        adapter=plan.adapter,
        sessions=sessions,
        main=main,
        precise_name=precise_name,
        helpers=plan.helpers if main == "tiny" or plan.engine == "cpu" else [],
        measured=plan.measured,
        tried=plan.tried,
        model=plan.model,
        load=plan.load,
        asked={"cameras": cameras, "analysis_fps": plan.analysis_fps},
    )


class Replanner:
    """Chooses the models again when the number of enabled cameras changes (§12.4), once the new
    number has held for ``after_s`` (an owner switching several cameras on in a row)."""

    def __init__(self, plan: DetectorPlan, after_s: float = 30.0) -> None:
        self.plan = plan
        self.after_s = after_s
        self._pending: int | None = None
        self._since = 0.0

    def tick(self, now: float, cameras: int) -> DetectorPlan | None:
        """The new plan when it is time for one, else None."""
        if cameras == self.plan.cameras:
            self._pending = None
            return None
        if cameras != self._pending:
            self._pending, self._since = cameras, now
            return None
        if now - self._since < self.after_s:
            return None
        self._pending = None
        self.plan = replan(self.plan, cameras)
        return self.plan


def _rates(measured: dict[str, float]) -> str:
    return ", ".join(f"{k} {v:.0f}/s" for k, v in measured.items()) or "not measured"
