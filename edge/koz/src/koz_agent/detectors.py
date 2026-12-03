"""Person detectors: ``yolox`` (YOLOX-tiny or YOLOX-s on ONNX Runtime, on the CPU or an NVIDIA GPU
through CUDA) and ``sim`` (the generated scene's true boxes).

``make_detector`` picks the device: ``auto`` takes CUDA when ONNX Runtime has the provider and a
test picture works on it, else the CPU (logged either way); ``cuda`` insists; ``cpu`` never asks.

YOLOX-tiny takes 416×416 (YOLOX-s 640×640): the frame is resized keeping its ratio into the
top-left corner of a canvas filled with 114, kept BGR and float32 0–255 with no mean/std (the
current YOLOX preprocessing; ``legacy_norm`` switches to the old RGB, /255, mean/std one), NCHW.
The output (1, 3549, 85) (8400 rows for 640) is decoded on the grids of strides 8, 16 and
32: ``xy = (xy + grid) * stride``, ``wh = exp(wh) * stride``; score = objectness × the person
class (0), kept from 0.35, then NMS at IoU 0.45 and scaled back to the frame.
"""

from __future__ import annotations

import logging
import statistics
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from .frames import Detection, Frame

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


def cuda_available() -> bool:
    """Whether this ONNX Runtime build has the CUDA provider (``onnxruntime-gpu``). It says
    nothing about a working GPU: ``make_detector`` tries a picture to know."""
    try:
        import onnxruntime as ort
    except ImportError:
        return False
    return "CUDAExecutionProvider" in ort.get_available_providers()


_PRELOADED: list[bool] = []


def _preload_cuda(ort) -> None:
    """Load NVIDIA's CUDA and cuDNN libraries from their pip wheels, once (ORT ≥ 1.21)."""
    if _PRELOADED:
        return
    _PRELOADED.append(True)
    # ORT 1.32 warns "No registered plugin EP device found" for the classic CUDA provider, which
    # still runs every node on the GPU (checked with its profiler): errors only.
    ort.set_default_logger_severity(3)
    preload = getattr(ort, "preload_dlls", None)
    if preload is None:
        return
    try:
        preload()
    except Exception as exc:  # the system's own CUDA may still work
        log.warning("could not preload the CUDA libraries: %s", exc)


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
    ) -> None:
        import onnxruntime as ort

        if device not in ("cpu", "cuda"):
            raise ValueError(f"device is cpu or cuda, not {device!r}")
        options = ort.SessionOptions()
        options.intra_op_num_threads = intra_threads
        options.inter_op_num_threads = inter_threads
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        providers: list = ["CPUExecutionProvider"]
        if device == "cuda":
            if not cuda_available():
                raise DetectorError("this ONNX Runtime has no CUDA provider (onnxruntime-gpu)")
            _preload_cuda(ort)
            cuda = {"device_id": 0, "arena_extend_strategy": "kSameAsRequested"}
            providers = [("CUDAExecutionProvider", cuda), "CPUExecutionProvider"]
        self.session = ort.InferenceSession(str(model_path), options, providers=providers)
        if device == "cuda" and self.session.get_providers()[0] != "CUDAExecutionProvider":
            raise DetectorError("the CUDA provider did not start (see ONNX Runtime's warning)")
        self.device = device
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

    def detect(self, frame: Frame) -> list[Detection]:
        return self.detect_image(frame.image)

    def detect_image(self, image: np.ndarray) -> list[Detection]:
        started = time.perf_counter()
        tensor, ratio = preprocess(image, self.size, legacy_norm=self.legacy_norm)
        raw = self.session.run(None, {self.input_name: tensor})[0]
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
    precise: DetectorPool | None = None  # a stronger model for the counter cameras (s or m)
    precise_cost: float = 1.0  # one precise analysis in the main model's analyses


GPU_MODEL_S_MIN = 150.0  # pictures a second YOLOX-s must reach on the GPU to be the default
PRECISE_MIN = 6.0  # …and to stand beside YOLOX-tiny for the counter cameras
# The box keeps faint detections too: they only continue someone already tracked (tracker.py),
# so a person half hidden in a queue keeps their box, id and wait.
FAINT_SCORE = 0.15
CPU_THREADS = 2  # ONNX Runtime threads per CPU session (at most 4: the laptop runs hot)


def _rate(detector: YoloxDetector, seconds: float = 1.0) -> float:
    return detector.throughput(np.zeros((360, 640, 3), np.uint8), threads=1, seconds=seconds)


def plan_detectors(
    model_for: Callable[[str], Path],
    *,
    device: str = "auto",
    model: str = "auto",
    legacy_norm: bool = False,
    cpu_helpers: int | None = None,
    measure: bool = True,
) -> DetectorPlan:
    """The detectors for ``run`` (§12.4), measured on this PC.

    - ``cpu``: one YOLOX-tiny session, the pharmacy PC's quiet default (``cpu_helpers`` adds
      sessions for a stronger PC).
    - ``cuda``, or ``auto`` with a working GPU: YOLOX-s alone when the GPU runs it at least 150
      times a second; otherwise YOLOX-tiny on the GPU, plus ``cpu_helpers`` CPU sessions (none by
      default: on the i5-13420H a helper adds about a quarter more and heats the CPU past 90 °C)
      for the overflow, all one model so a camera's boxes never change style. One session per
      device: several callers on one GPU session were measured slower than one.
    - ``max`` (a laptop on its charger): YOLOX-s on every camera and YOLOX-m, the most accurate,
      on the counter cameras (YOLOX-s there when YOLOX-m is missing or too slow).
    """
    if device not in ("auto", "cpu", "cuda"):
        raise ValueError(f"device is auto, cpu or cuda, not {device!r}")
    if model not in ("auto", "tiny", "s", "max"):
        raise ValueError(f"model is auto, tiny, s or max, not {model!r}")
    from .model import MODELS

    def make(name: str, dev: str) -> YoloxDetector:
        spec = MODELS[name]
        detector = YoloxDetector(
            model_for(name),
            device=dev,
            label=spec.label,
            legacy_norm=legacy_norm,
            intra_threads=CPU_THREADS,
            score_threshold=FAINT_SCORE,
        )
        detector.detect_image(np.zeros((360, 640, 3), np.uint8))  # it really runs
        return detector

    first = {"auto": "tiny", "max": "s"}.get(model, model)
    gpu: dict[str, YoloxDetector] = {}
    if device in ("auto", "cuda") and cuda_available():
        try:
            gpu[first] = make(first, "cuda")
        except Exception as exc:
            if device == "cuda":
                raise DetectorError(f"the GPU cannot run the detector: {exc}") from exc
            log.warning("the GPU cannot run the detector (%s); using the CPU", exc)
    elif device == "cuda":
        raise DetectorError("this ONNX Runtime has no CUDA provider (install the gpu group)")

    measured: dict[str, float] = {}
    if gpu:
        name = first
        if measure:
            measured[f"cuda-{first}"] = _rate(gpu[first])
        if model == "max":
            try:
                gpu["m"] = make("m", "cuda")
                if measure:
                    measured["cuda-m"] = _rate(gpu["m"])
            except Exception as exc:  # the m model missing or failing: s on the counters too
                log.warning("YOLOX-m cannot run on the GPU (%s)", exc)
        if model == "auto" and measure:
            try:
                gpu["s"] = make("s", "cuda")
                measured["cuda-s"] = _rate(gpu["s"])
            except Exception as exc:  # the s model missing or failing: tiny it is
                log.warning("YOLOX-s cannot run on the GPU (%s)", exc)
            if measured.get("cuda-s", 0.0) >= GPU_MODEL_S_MIN:
                name = "s"
        chosen = [gpu[name]]
        helpers = 0
        if name == "tiny":
            helpers = max(0, cpu_helpers or 0)
        for _ in range(helpers):
            chosen.append(make(name, "cpu"))
        if helpers and measure:
            measured[f"cpu-{name}"] = _rate(chosen[1])
        total = measured.get(f"cuda-{name}", 0.0) + helpers * measured.get(f"cpu-{name}", 0.0)
        extra = f" + {helpers} CPU helper{'s' if helpers > 1 else ''}" if helpers else ""
        note = f"{MODELS[name].label} on CUDA{extra}"
        precise, cost = None, 1.0
        if name == "tiny" and "s" in gpu and measured.get("cuda-s", 0.0) >= PRECISE_MIN:
            # In the crowd at a counter YOLOX-s finds about a third more people (measured on a
            # pharmacy's stills): it takes the counter cameras, its cost counted in the budget.
            precise = DetectorPool([gpu["s"]])
            cost = measured[f"cuda-{name}"] / measured["cuda-s"]
            note += f", {MODELS['s'].label} for the counters"
        elif name == "s" and "m" in gpu and measured.get("cuda-m", 0.0) >= PRECISE_MIN:
            # The most accurate model where the queue is: 46.9 COCO AP against YOLOX-s's 40.5.
            precise = DetectorPool([gpu["m"]])
            cost = measured["cuda-s"] / measured["cuda-m"]
            note += f", {MODELS['m'].label} for the counters"
        log.info("detector: %s (%s)", note, _rates(measured))
        budget = float(max(6, round(total * 0.8)))
        return DetectorPlan(DetectorPool(chosen), budget, measured, note, precise, cost)

    if model == "max":
        first = "tiny"  # the CPU keeps its quiet model whatever was asked for the GPU
    helpers = max(0, cpu_helpers or 0)
    chosen = [make(first, "cpu") for _ in range(1 + helpers)]
    budget = 6.0
    if helpers and measure:
        measured[f"cpu-{first}"] = _rate(chosen[0])
        budget = float(max(6, round(measured[f"cpu-{first}"] * (1 + helpers) * 0.8)))
    note = f"{MODELS[first].label} on the CPU" + (f" ×{1 + helpers}" if helpers else "")
    log.info("detector: %s", note)
    return DetectorPlan(DetectorPool(chosen), budget, measured, note)


def _rates(measured: dict[str, float]) -> str:
    return ", ".join(f"{k} {v:.0f}/s" for k, v in measured.items()) or "not measured"
