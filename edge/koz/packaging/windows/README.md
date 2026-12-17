# The Windows installer of the Ko‘z box

`DaybookKoz-Setup-<version>.exe` (about 230 MB) installs the agent for one Windows user, without
admin rights, into `%LOCALAPPDATA%\Programs\Daybook Ko‘z`: the agent frozen by PyInstaller (one
folder, two programs) with ONNX Runtime for DirectML, OpenCV, the ffmpeg of imageio-ffmpeg and the
three YOLOX models. The two programs are the same code:

- `koz-agent.exe`, a console program: the setup and every command (`status`, `stop`, `restart`,
  `speed`, …);
- `koz-box.exe`, without a window: `koz-box.exe run` is the box running in the background
  (docs/KOZ.md §14.1), a supervisor that starts the real work again when it ends, so there is no
  window anyone can close by mistake. Its log is `%LOCALAPPDATA%\Daybook\Koz\logs\koz.log` (5
  files of 5 MB), why it stopped each time is in `runs.jsonl` beside it. CI builds it on every push to a `koz/**` branch that changes
`edge/koz` (`.github/workflows/koz-windows.yml`) and keeps it as an artifact of the run, after
trying the built program and the installer on the runner (which has no GPU: DirectML falls back
to the CPU there).

## Building it on Windows

From `edge/koz`, with uv and Inno Setup 6 (`choco install innosetup`):

```
uv sync --no-group cpu --group dml --group build
uv run --no-sync pyinstaller packaging/windows/koz-agent.spec --noconfirm
"%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" /DAppVersion=0.4.0 packaging\windows\koz-setup.iss
```

- The spec first runs `build_assets.py`: it downloads YOLOX-tiny, -s and -m from Megvii's release
  into `build/models`, checks each against the SHA-256 pinned in `koz_agent/model.py` (a file
  already there with that SHA-256 is kept), and draws `build/koz.ico`.
- `dist/koz-agent/` is the program: `koz-agent.exe`, `koz-box.exe` and `_internal/` (one copy for
  both), with the models in `_internal/models` (`koz_agent.model.bundled_dirs()` finds them, so
  nothing is downloaded on the pharmacy's PC). It runs as it is: `dist\koz-agent\koz-agent.exe
  speed`.
- ISCC writes `dist/DaybookKoz-Setup-<version>.exe`. The version is `koz_agent.__version__`.
- Keep `--no-sync` on `uv run`: without it uv puts the CPU build of ONNX Runtime (the default
  group) back in place of the DirectML one.

The spec builds on Linux too (without the icon and the version resource), a quick way to try it.

## What the installer does

- Shortcuts: **Daybook Ko‘z** in the Start menu and on the desktop (`koz-agent.exe` with no
  arguments: the setup in the console for a new box; a box set up is started in the background
  and its status page opens), **Ko‘z sozlash** (`koz-agent setup`: every step again, then the box
  restarts with the new settings), **Ko‘z holati** (the status page, <http://127.0.0.1:8737>) and
  **Ko‘zni qayta ishga tushirish** (`koz-agent restart`: a box that runs starts again, one that
  doesn't is started).
- Starting with Windows is the setup's last step: the program registers a Task Scheduler task
  "Daybook Koz" (no admin) that runs `koz-box.exe run` 30 s after this user logs on, every 5
  minutes (nothing happens while the box runs: the task's IgnoreNew and the box's own lock) and
  when the session is unlocked; never stopped on battery or after a time limit. A box set up
  before 0.4 gets this task at its next start.
- While it runs, the box keeps the PC from going to sleep by itself (as a video player does; the
  screen may still turn off). Closing a laptop's lid or the sleep button still sleep it: on a PC
  used for Ko‘z set the lid to "Do nothing" (Control Panel → Power Options → Choose what closing
  the lid does). A PC that restarts (Windows updates) runs no box until someone signs in: on a PC
  used only for Ko‘z turn on automatic sign-in for its Windows account (`netplwiz`).
- A newer installer stops the running Ko‘z (`koz-agent stop`, so it is written down as a stop,
  then whatever still runs), replaces the program and starts it again (an interactive install:
  the **Daybook Ko‘z** checkbox at the end; a silent one: `koz-agent restart`, hidden). The
  pairing, the NVR login, the settings and the recordings in `%LOCALAPPDATA%\Daybook\Koz` stay.
- The uninstaller stops Ko‘z the same way, removes its task and asks whether to delete that data
  too (no, by default).

The installer is not signed, so Windows SmartScreen says "Windows protected your PC": **More info
→ Run anyway**.
