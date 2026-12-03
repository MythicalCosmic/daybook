# PyInstaller spec of the Ko‘z box for Windows (packaging/windows/README.md): one folder (onedir),
# a console program, with ONNX Runtime (DirectML), OpenCV, imageio-ffmpeg's ffmpeg binary and the
# three YOLOX models. From edge/koz, with the dml and build groups installed:
#
#   uv run --no-sync pyinstaller packaging/windows/koz-agent.spec --noconfirm
#
# It builds on Linux too (without the icon and version resource), which tries the spec there.

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

HERE = Path(SPECPATH)  # noqa: F821 (a global of PyInstaller's spec files)
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "src"))

import koz_agent  # noqa: E402
from build_assets import build_assets  # noqa: E402

VERSION = koz_agent.__version__
models, icon = build_assets(ROOT / "build")  # the models checked by their pinned SHA-256

datas = collect_data_files("koz_agent")  # status_page.html
datas += collect_data_files("imageio_ffmpeg", subdir="binaries")  # its ffmpeg binary
datas += [(str(path), "models") for path in models]  # koz_agent.model.bundled_dirs() finds them
binaries = collect_dynamic_libs("onnxruntime")  # onnxruntime.dll, DirectML.dll, the providers

a = Analysis(  # noqa: F821
    [str(HERE / "koz_main.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=collect_submodules("koz_agent"),
    # onnxruntime-directml depends on sympy for its model tools, which the box never uses
    excludes=["tkinter", "sympy", "mpmath", "pytest", "IPython", "matplotlib", "PIL"],
    noarchive=False,
)

version = None
if sys.platform == "win32":
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo,
        StringFileInfo,
        StringStruct,
        StringTable,
        VarFileInfo,
        VarStruct,
        VSVersionInfo,
    )

    numbers = (*(int(part) for part in VERSION.split(".")[:3]), 0)
    version = VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[
            StringFileInfo(
                [
                    StringTable(
                        "040904B0",
                        [
                            StringStruct("CompanyName", "Daybook"),
                            StringStruct("FileDescription", "Daybook Ko‘z camera analysis"),
                            StringStruct("FileVersion", VERSION),
                            StringStruct("InternalName", "koz-agent"),
                            StringStruct("OriginalFilename", "koz-agent.exe"),
                            StringStruct("ProductName", "Daybook Ko‘z"),
                            StringStruct("ProductVersion", VERSION),
                        ],
                    )
                ]
            ),
            VarFileInfo([VarStruct("Translation", [0x0409, 1200])]),
        ],
    )

pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="koz-agent",
    console=True,
    icon=str(icon) if sys.platform == "win32" else None,
    version=version,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="koz-agent")  # noqa: F821
