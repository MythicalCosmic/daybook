# Ko‘z box: the agent (`koz-agent`)

The Ko‘z agent runs on a PC at the pharmacy (Windows 10/11 or Linux, x86-64). It reads the
cameras, finds people with a small detector (YOLOX on the CPU, or on the GPU when the PC has one),
and sends Daybook only numbers, alerts and, when asked, pictures and short clips. The contract
with Daybook is [`docs/KOZ.md`](../../docs/KOZ.md); this folder is its own Python project.

## Install on Windows

The easy way for a pharmacy's Windows PC is the installer, `DaybookKoz-Setup-<version>.exe`
(CI builds it: the artifact of the "Ko‘z Windows installer" run; how it is made:
[packaging/windows](packaging/windows/README.md)). It brings everything: the program, ONNX
Runtime for any GPU (DirectML), ffmpeg and the three YOLOX models, so nothing is downloaded on the
PC.

1. **Run the installer.** It is not signed, so Windows may say "Windows protected your PC":
   click **More info**, then **Run anyway**. It needs no admin: it installs for this Windows user
   into `%LOCALAPPDATA%\Programs\Daybook Ko‘z` and puts **Daybook Ko‘z** in the Start menu and on
   the desktop.
2. **Answer the setup.** At the end it opens **Daybook Ko‘z**, a console window that asks three
   things, in Uzbek with English in brackets:
   - **Pairing.** In Daybook open **Ko‘z → Cameras and boxes → Pair a box**, choose the branch,
     copy the command it shows (`koz-agent pair https://… KOZ-…`), paste it into the window
     (right-click or Ctrl+V) and press Enter. The code works once, for 15 minutes. Only the code
     works too: the window then asks for Daybook's address.
   - **The NVR.** Its address (for example `192.168.1.64`), the user (Enter for `admin`) and the
     password. The password is not shown while it is typed and is kept only on this PC. It is
     tried once: Hikvision locks an account after a few wrong tries, so check it first.
   - **Start with Windows.** Enter for yes: Ko‘z then starts by itself 30 s after this user logs
     on, again within 5 minutes whenever it isn't running, and when the PC is unlocked (a Task
     Scheduler task "Daybook Koz", no admin needed).
3. **Ko‘z runs in the background** (`koz-box.exe`, no window, contract §14): the setup starts it,
   opens its status page, <http://127.0.0.1:8737>, and says the console window may be closed.
   If it stops for any reason it is started again; why it stopped is written down and Daybook
   shows it. **Ko‘z holati** in the Start menu opens the status page. Then, in Daybook, give each
   camera its role, draw its zones and switch it on.
4. **The PC itself.** While Ko‘z runs it keeps the PC from going to sleep by itself (the screen
   may still turn off). Closing a laptop's lid still sleeps it: on a PC used for Ko‘z set the
   lid to "Do nothing" (Control Panel → Power Options → Choose what closing the lid does). After
   a restart (Windows updates) nothing runs until someone signs in: on a PC used only for Ko‘z
   turn on automatic sign-in for its account (`netplwiz`).

Later, **Daybook Ko‘z** starts it in the background (or opens the status page when it already
runs), **Ko‘zni qayta ishga tushirish** restarts it, and **Ko‘z sozlash** in the Start menu asks
the three steps again (another NVR password, pairing again) and restarts it with them. The
uninstaller (Windows Settings → Apps) stops Ko‘z, removes its task and asks whether to delete
its data too.

At each start Ko‘z looks at the PC: it uses the GPU through DirectML when there is one (Intel,
AMD or NVIDIA; the faster one when there are two), measures YOLOX-tiny, -s and -m on it and takes
the most accurate model that keeps up with the cameras (contract §12.4); without a GPU it uses
YOLOX-tiny on the CPU. To see what it found, type in a console
`"%LOCALAPPDATA%\Programs\Daybook Ko‘z\koz-agent.exe" speed`; every run also writes it at the top
of its log (`%LOCALAPPDATA%\Daybook\Koz\logs\koz.log`).

## Setting up a pharmacy PC from source

1. **Install uv** (it brings its own Python):
   - Windows (PowerShell): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
   - Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`
2. **Get the agent** (this `edge/koz` folder) onto the PC and install it:

   ```
   cd edge/koz
   uv sync
   ```

   This installs NumPy, OpenCV (headless), ONNX Runtime, httpx and imageio-ffmpeg (which ships
   the `ffmpeg` binary). Nothing else.
3. **Check the PC**: `uv run koz-agent selftest`. The first run downloads the YOLOX-tiny model
   (20 MB, Apache-2.0) from Megvii's official release, checks its SHA-256 and prints how long one
   picture takes (about 33 ms on an i5-13420H). It also says which H.264 encoder this PC has and
   whether Daybook is reachable.
4. **Pair the box**: in Daybook open **Ko‘z → Cameras and boxes → Add a box**, choose the
   branch, and run the command it shows within 15 minutes:

   ```
   uv run koz-agent pair https://daybook.example KOZ-7F3K-92QD
   ```
5. **The NVR's login** (Hikvision): `uv run koz-agent nvr set 192.168.0.250`. The agent asks for
   the user and password (the password is not shown) and tries them **once**. A wrong login stops
   at once with "wrong NVR login" and nothing is saved: Hikvision locks an account after a few
   failed logins, so check the password before trying again. `--time` says how the NVR reads
   playback times: `auto` (its own zone, read from the NVR), `utc`, or an offset like `+05:00`.
6. **See the cameras**: `uv run koz-agent sources` lists the NVR channels (`nvr:3` is channel 3),
   other streams and the generated scene. A stream that is not on the NVR:
   `uv run koz-agent sources add rtsp kassa-2 rtsp://user:pass@192.168.0.64/stream2`.
7. **Run it**: `uv run koz-agent run`. The local status page is on
   <http://127.0.0.1:8737> (this PC only). Then, in Daybook, give each camera its role, draw its
   zones and switch it on: the agent analyses only enabled cameras, but sends a snapshot of every
   camera so they can be set up.

`run` is a small supervisor that runs the real work as a child process and starts it again
when it ends (contract §14.1); `run --no-supervisor` does it all in one process (debugging).
To start it with the PC: on Windows `uv run koz-agent setup` asks the steps of the installer's
setup, the last one registering the same task (it runs this folder's Python); on Linux a
systemd user unit (`ExecStart=/home/<user>/.local/bin/uv run --directory /opt/koz koz-agent run`,
`Restart=always`).

### The commands

| Command | What it does |
|---|---|
| `koz-agent` | No arguments (the installer's shortcut): a box not paired or without cameras gets the setup in the console; then, and on a set-up box, it starts the box in the background and opens its status page (or the page of the one already running). |
| `koz-agent setup` | The setup again, step by step: pairing, the NVR's login, starting with Windows. Then it starts (or restarts) the box. |
| `koz-agent pair <url> <code>` | Pairs the PC with Daybook once and keeps the token locally. |
| `koz-agent nvr set <host>` | Asks for the NVR's user and password, checks them once, keeps them; reads the RTSP port from the NVR. `--channels 1-24` when the NVR cannot list its channels, `--stream main` for main streams. `nvr list`, `nvr remove <host>`. |
| `koz-agent sources` | NVR channels, RTSP and file sources, the scenes. `--refresh` asks the NVR again; `--suggest-zones` prints zones that fit the scene; `add` / `remove`. |
| `koz-agent run` | The box (supervised, one per data folder), with the status page on :8737. `--scene demo` uses the generated scene instead of cameras (`--sim-cameras 24` for a camera wall); `--device`, `--model`, `--budget`, `--max-fps`, `--workers`, `--cpu-helpers`, `--no-record`, `--host`/`--port`, `--no-supervisor`. |
| `koz-agent status` | Whether the box runs, since when, its restarts and the last stop with why (also while stopped); exit 3 when it doesn't run; `--json`. |
| `koz-agent stop`, `restart` | Stop the running box, or restart it (start it when it isn't running), through the status page's local API (§14.6). |
| `koz-agent selftest` | Model, inference time, encoder, server reachability. |
| `koz-agent speed` | This PC (CPU, cores, RAM, graphics), the engine and models `run` chooses for its cameras, the measured rates and the analyses a second; `--cameras N` plans for N cameras, `--no-download`, `--device`, `--model`. |
| `koz-agent devserver` | A fake Daybook (device API only) for trying a box without the backend. |

## Privacy (contract §8)

- **No face recognition.** The detector finds the shape of a person, nothing more; nobody is
  identified, and nothing is compared between days or cameras.
- **Video stays at the pharmacy.** What leaves the PC: live frames only while someone watches the
  camera in Daybook (Daybook keeps them 10 s and never stores them), the alert photo of an
  incident, snapshots for setting up the cameras, and the clips someone asked for.
- **Masks** black out their area in everything the agent sends (snapshots, live frames, alert
  photos, recordings, so clips from the recorder too) and people inside them are ignored. Clips
  fetched from the NVR's own recording are not masked. With **privacy_blur**, heads are blurred
  on alert photos.
- **Passwords never leave the PC and are never logged.** The Daybook token and the camera and
  NVR passwords are kept with Windows DPAPI (only this Windows user on this PC can read them) or
  in a file with mode 600 on Linux. Addresses in the logs are masked (`rtsp://***@host…`).
- The local status page answers only on `127.0.0.1` and refuses requests for any other host name.

## How it keeps the PC cool

- One inference budget for all cameras (`--budget`): 60 % of what `run` measures at start on the
  CPU (at least 4 a second), 80 % on a GPU; each enabled camera at most `analysis_fps` (2 by
  default), taking turns; a camera a dashboard on this PC watches (§12) up to `--max-fps` (4 on
  the CPU, 12 on a GPU). The models are chosen for the enabled cameras, again when their number
  changes (§12.4). ONNX Runtime uses 2 threads per CPU session.
- Streams are read from the NVR's **sub-stream** (`…/Channels/<ch>02`); every packet is decoded,
  but pictures are converted only as often as they are needed. A camera nobody needs (not
  enabled, watched, recorded or cut for a clip) has its stream closed after 20 s (§14.7): its
  snapshot comes from the NVR's own picture.
- The recorder keeps only `counter` cameras (when `record_counter` is on), in H.264 segments of
  up to 60 s with a keyframe every second, for `record_hours`. The encoder is probed in this order:
  `h264_mf` (Windows Media Foundation, often hardware), `libopenh264`, `libx264`. This build of
  ffmpeg has `h264_mf` and `libx264` on Windows.

While Daybook is unreachable, minute stats and alerts wait on disk (SQLite, up to 7 days) and go
out in order when it is back. A revoked token makes the agent try once every 10 minutes.

## A PC with a GPU (contract §12.4)

The agent runs YOLOX on a GPU through ONNX Runtime: an NVIDIA GPU through CUDA, or any DirectX 12
GPU on Windows (Intel, AMD or NVIDIA) through DirectML. Each is its own build of ONNX Runtime, in
its own dependency group:

- **DirectML** (Windows; the build in the installer): `uv sync --no-group cpu --group dml`, then
  `uv run --no-sync koz-agent …` (a plain `uv run` puts the CPU build back).
- **CUDA** lives in its own environment, so the CPU one (`uv sync`, `uv run`) never replaces it:

  ```
  ./koz-gpu selftest          # Windows: koz-gpu.cmd; the first run installs ~2 GB of NVIDIA wheels
  ./koz-gpu run --port 8737   # the same commands as koz-agent
  ```

  (`koz-gpu` is `UV_PROJECT_ENVIRONMENT=.venv-gpu uv run --no-group cpu --group gpu koz-agent …`.)

`run --device auto` (the default) tries CUDA, then DirectML, then the CPU, keeps the first on which
a test picture works, and says so; with DirectML and two adapters (an integrated GPU and a
discrete one) it measures both and keeps the faster. It then knows the PC: it measures YOLOX-tiny,
-s and -m on the GPU and takes the most accurate model that keeps up with the cameras
(`max(6, cameras × 2)` analyses a second at 80 % of its rate; YOLOX-tiny when none does), with the
next more accurate one at the counters. `koz-agent speed` shows the choice for 4 to 32 cameras.
`--cpu-helpers 1` adds a CPU session of YOLOX-tiny for the overflow when tiny is chosen (a quarter
more, and a hotter CPU). Several callers on one GPU session were measured slower than one, so
there is one session per device and model, shared by the analysis workers. A GPU that fails while
running (a driver reset) hands its detector to the CPU for the rest of the run.

Measured on the i5-13420H / RTX 3050 6 GB laptop (2026-11-30 and 2026-12-03), pre- and
post-processing included: YOLOX-tiny 55–60 ms on the CPU (2 threads) and 20 ms on CUDA (48–50 a
second); YOLOX-s 140–230 ms on the CPU and 77 ms on CUDA (13 a second); YOLOX-m 6 a second on
CUDA. With 24 cameras that gives YOLOX-tiny on every camera and YOLOX-s at the counters; with 4,
YOLOX-s and YOLOX-m. Under CUDA load that GPU was held in P5 (memory at 780 MHz of 5,486, "SW
Power Cap" active at about 21 W of 40 W), so the numbers above are what it gives in that state; at
full clocks it runs YOLOX-s 65 and YOLOX-m 34 a second, and the plan then takes YOLOX-s with
YOLOX-m at the counters for 24 cameras by itself.

## The same-PC live view (contract §12)

When the Daybook dashboard runs in a browser on this PC, it reads the pictures straight from the
status server instead of through Daybook: `GET /local/hello`, `GET /local/stream?keys=…&fps=8
&width=640` (frames framed as `uint32` length, meta JSON, `uint32` length, JPEG; a ping every
2 s) and `GET /local/heatmap?key=…` (where people stood today, in memory only). Only the paired
Daybook's origin and `http://127.0.0.1` / `http://localhost` may read them from a browser.
A watched camera is analysed at the stream's rate (within `--max-fps` and the budget).
`predict=1` also sends the camera's newer pictures between two analyses, each box moved along
its track's velocity (`predicted: true`), so a wall plays smoothly even when the detector can
analyse each camera only 2–3 times a second.

## The generated scene

`koz-agent run --scene demo` needs no cameras: it draws a pharmacy seen by two ceiling cameras,
`sim:counter` (the counter, role `counter`) and `sim:door` (the entrance, role `entrance`), at
960×540, and uses the scene's exact boxes as detections. Customers come in through the sliding
door, queue at the two tills, are served (the pharmacist fetches the medicine from the shelves)
and leave with a paper bag, or without one if they waited too long.

| Scene | What happens |
|---|---|
| `calm` | Two pharmacists, a steady trickle; the queue stays at 0–2. |
| `rush` | A wave while one pharmacist is alone: the queue grows to 5–6, the second opens Kassa 2, it clears. |
| `break` | The only pharmacist steps away for 2.5 minutes while customers wait. |
| `demo` | calm → rush → break every 8 minutes: a queue alert around 3:00, nobody at the counter from 5:20 (an alert at about 6:50), back at 7:30. |

- `--at 150` starts 150 s into the loop (the rush); `--seed 3` brings other people; the same
  scene and seed always give the same pictures.
- `--sim-cameras 24`: a camera wall: pairs (Kassa N, Kirish N) of further pharmacies, each its
  own world with another seed and another moment of the loop (`sim:cam-03` …). It records nothing.
  `koz-agent sources --suggest-zones --sim-cameras 24` prints their zones.
- Without pairing the agent uses the scene's own zones (`koz-agent sources --suggest-zones`
  prints them) and shows everything on the status page; `?tv=1` is the full-screen TV view.
- To try the whole flow with a fake Daybook, in two terminals:

  ```
  uv run koz-agent devserver --auto-setup          # prints a pairing command
  uv run koz-agent pair http://127.0.0.1:8780 KOZ-…
  uv run koz-agent run --scene demo
  ```

  Set `KOZ_HOME` to a spare folder to keep such a trial apart from the real box.

## Where things are

`%LOCALAPPDATA%\Daybook\Koz` on Windows, `~/.local/share/daybook-koz` on Linux (`KOZ_HOME`
overrides it): `agent.json` (settings, no secrets), `secrets.dpapi` / `secrets.json`,
`config.json` (the last config from Daybook, so the box keeps working offline after a restart),
`outbox.sqlite3`, `models/`, `recordings/`, `logs/koz.log` (5 files of 5 MB), `runs.jsonl`
(every start and stop of the box, with why), `running.json` (while it runs), `local.key` (the
status page's local API) and `run.lock`.

## A fake NVR (development)

`devtools/fake_nvr.py` is a Hikvision NVR for trying many channels without a device: ISAPI with
digest auth on 127.0.0.1 (the channel list and status, the time, the RTSP port, pictures; five
wrong logins lock it for 30 minutes, as Hikvision does) and RTSP through
[MediaMTX](https://github.com/bluenviron/mediamtx) (MIT; download its binary, it is not in this
repo), each channel a looped video of the generated scene:

```
uv run python devtools/fake_nvr.py prepare --out /tmp/fakenvr --channels 24 --hevc 3,7
uv run python devtools/fake_nvr.py serve --videos /tmp/fakenvr --mediamtx ~/bin/mediamtx
KOZ_HOME=/tmp/koz-fake uv run koz-agent nvr set 127.0.0.1 --port 8081   # password: fake-nvr-only-123
KOZ_HOME=/tmp/koz-fake uv run koz-agent run --port 8747
```

`--no-channel-list` makes it answer 404 for the channel list (try `nvr set --channels 1-24`),
`--dead 5,9` keeps channels offline. Playback (`/Streaming/tracks`) is not faked. YOLOX finds the
drawn people of the scene (about 1.5 a frame): the fake is for the streams, the speed and the wall.

Measured with it on the i5-13420H / RTX 3050 laptop (2026-11-30, 24 channels of 640×360 at 15/s,
two of them H.265, YOLOX-tiny on the GPU held in P5): every camera analysed 1.6–1.7 times a
second (the one in focus 3.2), a wall stream of all 24 at 6/s × 480 px (`predict=1`, 92 %
predicted) and a focus stream at 12/s × 960 px, steady, 2.8 MB/s on loopback; the agent used
about 1.4 cores and 1.9 GB of RAM, the GPU 70 % at 20 W. OpenCV opens one stream at a time, so
FFmpeg's probing is cut to half a second (`OPENCV_FFMPEG_CAPTURE_OPTIONS`): 24 channels open in
9 s instead of 36. A 20 s RTSP outage is noticed at once (the channels show offline) and mended
on its own 25 s after the NVR is back (an NVR channel retries at least every 15 s, and the first
one back wakes the others); no channel moves to its main stream for an outage.

## Development

```
cd edge/koz
uv sync
uv run pytest
```

The tests cover geometry, the tracker, line crossings, waits, the incident hysteresis, minute
stats, the client (with `httpx.MockTransport`) and its offline queue, the YOLOX decode on
synthetic tensors, the scene, NVR URLs and XML, the recorder's maths with a real encode, the
status page, and an end-to-end run: both sim cameras on the demo scene against a fake Daybook for
10 minutes of scene time (on a fake clock, in about 10 s). Tests that need the encoder or the
downloaded model skip themselves when those are missing. No test opens a webcam or contacts a
device.

The side of an entrance line (§4) is named as people see the picture: walking from A to B, `left`
is your left hand. Image y grows downwards, so `left` is where (B − A) × (P − A) < 0; for a line
drawn left to right, `left` is the side above it. The dashboard's zone editor draws the same arrow.
