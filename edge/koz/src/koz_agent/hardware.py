"""What this PC has, for ``koz-agent speed``, the start of ``run`` and the status page: the CPU's
name, cores and threads, the RAM and the graphics adapters.

On Windows the adapters come from DXGI (``dxgi.dll`` through ``ctypes``, no process started) in the
order DirectML numbers them (its ``device_id``), the software one (Microsoft Basic Render Driver)
marked; when that fails, from PowerShell's ``Win32_VideoController`` (names only). On Linux, the
NVIDIA GPUs that ``nvidia-smi`` lists. Every probe fails quietly: a PC that hides something shows
less, it never stops the box.
"""

from __future__ import annotations

import ctypes
import functools
import logging
import os
import platform
import shutil
import struct
import subprocess
import sys
import uuid
from dataclasses import dataclass

log = logging.getLogger(__name__)

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NVIDIA, INTEL, AMD, MICROSOFT = 0x10DE, 0x8086, 0x1002, 0x1414
ENGINES = {"cpu": "CPU", "cuda": "CUDA", "dml": "DirectML"}


@dataclass(frozen=True)
class Gpu:
    name: str
    index: int | None = None  # DirectML's device_id (DXGI's adapter order); None when unknown
    memory_mb: int | None = None  # its own video memory (an integrated GPU uses the RAM)
    vendor: int | None = None  # PCI vendor id: 0x10DE NVIDIA, 0x8086 Intel, 0x1002 AMD
    software: bool = False  # Microsoft's software renderer: no GPU at all

    def describe(self) -> str:
        if self.software:
            return f"{self.name} (software, not a GPU)"
        details = []
        if self.index is not None:
            details.append(f"adapter {self.index}")
        if self.memory_mb and self.memory_mb >= 512:
            details.append(f"{self.memory_mb / 1024:.1f} GB")
        elif self.index is not None:
            details.append("shares the RAM")
        return self.name + (f" ({', '.join(details)})" if details else "")


@dataclass(frozen=True)
class Hardware:
    cpu: str
    cores: int | None
    threads: int | None
    ram_gb: float | None
    gpus: tuple[Gpu, ...] = ()
    os: str = ""

    @property
    def gpu_names(self) -> list[str]:
        return [gpu.name for gpu in self.gpus if not gpu.software]

    def adapter(self, engine: str, device_id: int = 0) -> str | None:
        """The name of the GPU an engine runs on, when this PC says it."""
        hardware = [gpu for gpu in self.gpus if not gpu.software]
        if engine == "dml":
            return next((g.name for g in hardware if g.index == device_id), None)
        if engine == "cuda":
            nvidia = [g for g in hardware if g.vendor == NVIDIA or "nvidia" in g.name.lower()]
            return nvidia[device_id].name if device_id < len(nvidia) else None
        return None

    def lines(self) -> list[str]:
        """The PC in two lines, for the console and the log."""
        cpu = self.cpu
        if self.cores and self.threads and self.cores != self.threads:
            cpu += f", {self.cores} cores / {self.threads} threads"
        elif self.threads:
            cpu += f", {self.threads} cores"
        ram = f", {self.ram_gb:g} GB RAM" if self.ram_gb else ""
        seen: dict[str, int] = {}
        shown = [gpu for gpu in self.gpus if not gpu.software] or self.gpus
        for gpu in shown:  # Windows' software renderer only when there is no GPU, often twice
            text = gpu.describe()
            seen[text] = seen.get(text, 0) + 1
        gpus = "; ".join(t + (f" ×{n}" if n > 1 else "") for t, n in seen.items()) or "none found"
        return [f"PC: {cpu}{ram}, {self.os}", f"Graphics: {gpus}"]

    def as_json(self) -> dict:
        return {
            "cpu": self.cpu,
            "cores": self.cores,
            "threads": self.threads,
            "ram_gb": self.ram_gb,
            "gpus": self.gpu_names,
            "os": self.os,
        }


def _quietly(probe, default=None):
    try:
        value = probe()
    except Exception as exc:  # a probe that fails shows less, never stops the box
        log.debug("hardware probe %s failed: %s", getattr(probe, "__name__", probe), exc)
        return default
    return default if value is None else value


@functools.lru_cache(maxsize=1)
def detect() -> Hardware:
    """This PC, probed once."""
    return Hardware(
        cpu=_quietly(cpu_name, "") or platform.processor() or "unknown CPU",
        cores=_quietly(physical_cores),
        threads=os.cpu_count(),
        ram_gb=_quietly(ram_gb),
        gpus=tuple(_quietly(gpus, [])),
        os=_os_name(),
    )


def _os_name() -> str:
    """``Windows 11``, ``Windows 2025Server``, ``Linux 6.12…``. Python 3.12 and later tell 11 from
    10 themselves; before, Windows 11 said 10 with a build from 22000."""
    system, release = platform.system(), platform.release()
    if system == "Windows" and release == "10":
        try:
            if int(platform.version().split(".")[-1]) >= 22000:
                release = "11"
        except ValueError:
            pass
    return f"{system} {release}".strip()


# --- the CPU and the RAM ------------------------------------------------------------------------


def cpu_name() -> str | None:
    if sys.platform == "win32":
        import winreg

        path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            value = winreg.QueryValueEx(key, "ProcessorNameString")[0]
        return " ".join(str(value).split()) or None
    if sys.platform.startswith("linux"):
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("model name"):
                    return " ".join(line.split(":", 1)[1].split()) or None
    return platform.processor() or None


def physical_cores() -> int | None:
    if sys.platform == "win32":
        return _windows_cores()
    if not sys.platform.startswith("linux"):
        return None
    cores, physical, core = set(), None, None
    with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as fh:
        for line in [*fh, ""]:
            key, _, value = line.partition(":")
            if key.strip() == "physical id":
                physical = value.strip()
            elif key.strip() == "core id":
                core = value.strip()
            elif not line.strip():
                if core is not None:
                    cores.add((physical, core))
                physical = core = None
    return len(cores) or None


def _windows_cores() -> int | None:
    """``GetLogicalProcessorInformationEx(RelationProcessorCore)``: one record per core."""
    get = ctypes.WinDLL("kernel32").GetLogicalProcessorInformationEx  # type: ignore[attr-defined]
    get.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    get.restype = ctypes.c_int
    size = ctypes.c_uint32(0)
    get(0, None, ctypes.byref(size))  # too small on purpose: it says how much it needs
    if not size.value:
        return None
    buffer = ctypes.create_string_buffer(size.value)
    if not get(0, buffer, ctypes.byref(size)):
        return None
    raw, offset, count = buffer.raw[: size.value], 0, 0
    while offset + 8 <= len(raw):
        relationship, length = struct.unpack_from("<II", raw, offset)
        if length == 0:
            break
        count += relationship == 0
        offset += length
    return count or None


def ram_gb() -> float | None:
    total, _free = memory()
    return round(total / 2**30, 1) if total else None


class _MemoryStatus(ctypes.Structure):  # MEMORYSTATUSEX
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
        (name, ctypes.c_uint64)
        for name in ("total", "avail", "pf", "pf_avail", "virt", "virt_avail", "ext")
    ]


class _ProcessMemory(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS
    _fields_ = [("cb", ctypes.c_uint32), ("page_faults", ctypes.c_uint32)] + [
        (name, ctypes.c_size_t)
        for name in (
            "peak_working_set",
            "working_set",
            "quota_peak_paged",
            "quota_paged",
            "quota_peak_nonpaged",
            "quota_nonpaged",
            "pagefile",
            "peak_pagefile",
        )
    ]


def memory() -> tuple[int | None, int | None]:
    """The PC's RAM in bytes: (total, available now). Cheap: one call, or one small file."""
    try:
        if sys.platform == "win32":
            status = _MemoryStatus()
            status.length = ctypes.sizeof(_MemoryStatus)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
                return None, None
            return int(status.total), int(status.avail)
        found: dict[str, int] = {}
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                key, _, value = line.partition(":")
                if key in ("MemTotal", "MemAvailable"):
                    found[key] = int(value.split()[0]) * 1024
        return found.get("MemTotal"), found.get("MemAvailable")
    except (OSError, ValueError, AttributeError):
        try:
            return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"), None
        except (OSError, ValueError, AttributeError):
            return None, None


def process_memory() -> int | None:
    """This process's memory in use (its resident set / working set), in bytes."""
    try:
        if sys.platform == "win32":
            kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            kernel32.K32GetProcessMemoryInfo.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(_ProcessMemory),
                ctypes.c_uint32,
            ]
            kernel32.K32GetProcessMemoryInfo.restype = ctypes.c_int
            counters = _ProcessMemory()
            counters.cb = ctypes.sizeof(_ProcessMemory)
            process = kernel32.GetCurrentProcess()
            if not kernel32.K32GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
                return None
            return int(counters.working_set)
        with open("/proc/self/statm", encoding="ascii") as fh:
            return int(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, AttributeError, IndexError):
        return None


@functools.lru_cache(maxsize=1)
def os_label() -> str:
    """``Windows 10 (19045)``, ``Windows 11 (26100)``: the system and its build (health, §14.5);
    ``Linux 6.12.1``."""
    name = _os_name()
    if platform.system() == "Windows":
        build = platform.version().split(".")[-1]
        if build.isdigit():
            return f"{name} ({build})"
    return name


# --- the graphics adapters ----------------------------------------------------------------------


def gpus() -> list[Gpu]:
    if sys.platform == "win32":
        found = _quietly(dxgi_adapters, [])
        return found or _quietly(_video_controllers, [])
    if sys.platform.startswith("linux"):
        return _quietly(_nvidia_smi, [])
    return []


def dml_adapters() -> list[Gpu]:
    """The adapters DirectML can be given as ``device_id``, hardware ones only (Windows)."""
    if sys.platform != "win32":
        return []
    return [gpu for gpu in detect().gpus if gpu.index is not None and not gpu.software]


class _Guid(ctypes.Structure):
    _fields_ = [
        ("data1", ctypes.c_uint32),
        ("data2", ctypes.c_uint16),
        ("data3", ctypes.c_uint16),
        ("data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def of(cls, text: str) -> _Guid:
        u = uuid.UUID(text)
        return cls(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))


class _AdapterDesc1(ctypes.Structure):  # DXGI_ADAPTER_DESC1
    _fields_ = [
        ("description", ctypes.c_wchar * 128),
        ("vendor_id", ctypes.c_uint32),
        ("device_id", ctypes.c_uint32),
        ("subsys_id", ctypes.c_uint32),
        ("revision", ctypes.c_uint32),
        ("dedicated_video_memory", ctypes.c_size_t),
        ("dedicated_system_memory", ctypes.c_size_t),
        ("shared_system_memory", ctypes.c_size_t),
        ("luid_low", ctypes.c_uint32),
        ("luid_high", ctypes.c_int32),
        ("flags", ctypes.c_uint32),
    ]


IID_IDXGIFactory1 = "770aae78-f26f-4dba-a829-253c83d1b387"
DXGI_ADAPTER_FLAG_SOFTWARE = 2
# The COM vtable slots: IUnknown 0–2, IDXGIObject 3–6, IDXGIFactory 7–11, IDXGIFactory1 12–13;
# IDXGIAdapter 7–9, IDXGIAdapter1 10.
_RELEASE, _ENUM_ADAPTERS1, _GET_DESC1 = 2, 12, 10


def _method(obj: ctypes.c_void_p, slot: int, restype, *argtypes):
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[slot])  # type: ignore[attr-defined]


def _release(obj: ctypes.c_void_p) -> None:
    if obj.value:
        _method(obj, _RELEASE, ctypes.c_ulong)(obj)


def dxgi_adapters() -> list[Gpu]:
    """``IDXGIFactory1::EnumAdapters1``: the order ONNX Runtime's DirectML ``device_id`` uses."""
    dxgi = ctypes.WinDLL("dxgi")  # type: ignore[attr-defined]
    create = dxgi.CreateDXGIFactory1
    create.restype = ctypes.c_long
    create.argtypes = [ctypes.POINTER(_Guid), ctypes.POINTER(ctypes.c_void_p)]
    factory = ctypes.c_void_p()
    if create(ctypes.byref(_Guid.of(IID_IDXGIFactory1)), ctypes.byref(factory)) < 0:
        return []
    found: list[Gpu] = []
    try:
        enum = _method(
            factory, _ENUM_ADAPTERS1, ctypes.c_long, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)
        )
        for index in range(16):
            adapter = ctypes.c_void_p()
            if enum(factory, index, ctypes.byref(adapter)) < 0 or not adapter.value:
                break  # DXGI_ERROR_NOT_FOUND: no more adapters
            try:
                desc = _AdapterDesc1()
                get_desc = _method(
                    adapter, _GET_DESC1, ctypes.c_long, ctypes.POINTER(_AdapterDesc1)
                )
                if get_desc(adapter, ctypes.byref(desc)) < 0:
                    continue
                software = bool(desc.flags & DXGI_ADAPTER_FLAG_SOFTWARE) or (
                    desc.vendor_id == MICROSOFT and desc.device_id == 0x8C
                )
                found.append(
                    Gpu(
                        name=desc.description.strip() or f"adapter {index}",
                        index=index,
                        memory_mb=int(desc.dedicated_video_memory // 2**20),
                        vendor=int(desc.vendor_id),
                        software=software,
                    )
                )
            finally:
                _release(adapter)
    finally:
        _release(factory)
    return found


def _video_controllers() -> list[Gpu]:
    command = "Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }"
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=20,
        creationflags=NO_WINDOW,
    )
    return [Gpu(name=line.strip()) for line in result.stdout.splitlines() if line.strip()]


def _nvidia_smi() -> list[Gpu]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    result = subprocess.run(
        [exe, "--query-gpu=index,name,memory.total", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=10,
    )
    found = []
    for line in result.stdout.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) >= 3 and parts[1]:
            memory = int(float(parts[2])) if parts[2].replace(".", "", 1).isdigit() else None
            found.append(Gpu(name=parts[1], memory_mb=memory, vendor=NVIDIA))
    return found


# --- the report ---------------------------------------------------------------------------------


def plan_lines(plan, *, budget: float | None = None) -> list[str]:
    """What ``plan_detectors`` chose, in words: the engine, the measured rates, the models and the
    analyses a second for all cameras (``budget`` when ``--budget`` changed it)."""
    from .model import MODELS

    engine = ENGINES.get(plan.engine, plan.engine)
    where = f"{engine} on {plan.adapter}" if plan.adapter else engine
    lines = [f"Engine: {where}" + (f" ({'; '.join(plan.tried)})" if plan.tried else "")]
    rates = plan.rates()
    if rates:
        measured = ", ".join(f"{MODELS[name].label} {rate:.0f}/s" for name, rate in rates.items())
        lines.append(f"Measured: {measured} (pictures a second, one at a time, on {engine})")
    models = f"{plan.pool.label} on every camera"
    if plan.precise is not None:
        models += f", {plan.precise.label} at the counters"
    if plan.cameras:
        fps = f"{plan.analysis_fps:g}"
        models += f" ({plan.cameras} cameras × {fps}/s need {plan.cameras * plan.analysis_fps:g})"
    lines.append(f"Models: {models}")
    total = plan.budget if budget is None else budget
    lines.append(f"Analyses a second for all cameras: {total:g}")
    return lines


def plan_json(pc: Hardware, plan, budget: float) -> dict:
    """The status page's ``hardware`` block: this PC, then the engine, its adapter, the measured
    rates, the models and the analyses a second for all cameras (``plan`` None: the scene)."""
    data: dict = pc.as_json()
    if plan is None:
        data.update(engine=None, model="sim", budget=budget)
        return data
    data.update(
        engine=plan.engine,
        adapter=plan.adapter,
        measured={key: round(rate, 1) for key, rate in plan.measured.items()},
        model=plan.pool.full_name,
        precise=plan.precise.full_name if plan.precise is not None else None,
        cameras=plan.cameras,
        need=plan.need,
        budget=budget,
    )
    if plan.tried:
        data["tried"] = list(plan.tried)
    return data
