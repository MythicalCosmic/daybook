# The Windows installer of the Ko‘z box

`DaybookKoz-Setup-<version>.exe` (about 230 MB) installs the agent for one Windows user, without
admin rights, into `%LOCALAPPDATA%\Programs\Daybook Ko‘z`: the agent frozen by PyInstaller (one
folder, a console program) with ONNX Runtime for DirectML, OpenCV, the ffmpeg of imageio-ffmpeg
and the three YOLOX models. CI builds it on every push to a `koz/**` branch that changes
`edge/koz` (`.github/workflows/koz-windows.yml`) and keeps it as an artifact of the run, after
trying the built program and the installer on the runner (which has no GPU: DirectML falls back
to the CPU there).

## Building it on Windows

From `edge/koz`, with uv and Inno Setup 6 (`choco install innosetup`):

```
uv sync --no-group cpu --group dml --group build
uv run --no-sync pyinstaller packaging/windows/koz-agent.spec --noconfirm
"%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" /DAppVersion=0.2.0 packaging\windows\koz-setup.iss
```

- The spec first runs `build_assets.py`: it downloads YOLOX-tiny, -s and -m from Megvii's release
  into `build/models`, checks each against the SHA-256 pinned in `koz_agent/model.py` (a file
  already there with that SHA-256 is kept), and draws `build/koz.ico`.
- `dist/koz-agent/` is the program: `koz-agent.exe` and `_internal/`, with the models in
  `_internal/models` (`koz_agent.model.bundled_dirs()` finds them, so nothing is downloaded on the
  pharmacy's PC). It runs as it is: `dist\koz-agent\koz-agent.exe speed`.
- ISCC writes `dist/DaybookKoz-Setup-<version>.exe`. The version is `koz_agent.__version__`.
- Keep `--no-sync` on `uv run`: without it uv puts the CPU build of ONNX Runtime (the default
  group) back in place of the DirectML one.

The spec builds on Linux too (without the icon and the version resource), a quick way to try it.

## What the installer does

- Shortcuts: **Daybook Ko‘z** in the Start menu and on the desktop (the program with no arguments:
  the setup in the console for a new box, else it runs), **Ko‘z sozlash** in the Start menu
  (`koz-agent setup`: every step again) and **Ko‘z holati** (the status page,
  <http://127.0.0.1:8737>).
- Starting with Windows is the setup's last step: the program itself registers a Task Scheduler
  task "Daybook Koz" that runs `koz-agent.exe run` 30 s after this user logs on (no admin).
- A newer installer stops the running Ko‘z and replaces the program; the pairing, the NVR login,
  the settings and the recordings in `%LOCALAPPDATA%\Daybook\Koz` stay.
- The uninstaller stops Ko‘z, removes its task and asks whether to delete that data too (no, by
  default).

The installer is not signed, so Windows SmartScreen says "Windows protected your PC": **More info
→ Run anyway**.
