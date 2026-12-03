# Ko‘z on one laptop

Showing Ko‘z at a pharmacy without installing anything there: Daybook (the backend and the built
dashboard), its database and the Ko‘z box all run on one laptop, which joins the pharmacy's
network and reads the cameras from the NVR. Pictures go from the box straight to the browser on
the same PC (docs/KOZ.md §12); nothing goes to a production server. Linux only, for now.

## What it needs

- Docker (Postgres and Redis from `docker-compose.yml`), uv, Node and npm, `curl`, Chrome or
  Firefox. An NVIDIA GPU makes 24 cameras smooth; without one the box falls back to the CPU at a
  lower rate per camera.
- A `.env` for development: `DJANGO_DEBUG=true`, `DASHBOARD_DEV_LOGIN=true`,
  `TELEGRAM_DRY_RUN=true` and **no real bot tokens** (two pollers on one token fight, and nobody
  should get alerts from a demo). The launcher refuses to start without the last two.

## Commands

`scripts/koz-laptop.sh <command>` (or a `koz` wrapper on the PATH that runs it):

| Command | What it does |
|---|---|
| `start` (default) | The real cameras: Postgres and Redis, the dashboard build (once), Daybook on `127.0.0.1:28000` (gunicorn, `config.settings.laptop`), the company "911 Dorixona" with its box (`manage.py koz_laptop`), pairing, the NVR's login the first time (typed by whoever runs it, tried once), the box on `127.0.0.1:8737`, every camera switched on the first time, and the live wall in the browser. |
| `sim` | The same with the generated pharmacy (24 cameras, no NVR) for the company "Ko‘z sinov dorixonasi", with the scene's zones. |
| `nvr` | Type the NVR's login again. |
| `record [minutes] [channels]` | Save a few minutes of some cameras to MP4 on this laptop, as the NVR sends them (`koz record 5 6,9`; default 5 minutes of `KOZ_RECORD_CHANNELS`), into `~/Videos/koz-tuning/`, for tuning the detection on a busy moment. They show customers: keep them on the laptop and delete them after. |
| `status` | What runs, cameras online, analysed frames a second, errors. |
| `open` | The live wall in the browser (signed in as the demo owner). |
| `logs` | Follow the box's and Daybook's logs (`~/.local/state/daybook-koz-laptop/`). |
| `stop` | Stop the box and Daybook; the data stays in Docker. |

The first `start` on a fresh database also runs `seed_demo` (Demo Dorixona has 14 days of Ko‘z
numbers for the overview).

## Settings (environment)

| Variable | Default | |
|---|---|---|
| `KOZ_NVR` | `192.168.0.250` | The NVR's address. |
| `KOZ_NVR_PORT`, `KOZ_RTSP_PORT` | `80`, `554` | Its web (ISAPI) and RTSP ports. |
| `KOZ_WIFI` | | The Wi-Fi with the cameras, named in the hint when the NVR doesn't answer. |
| `KOZ_NVR_ARGS` | | Extra `koz-agent nvr set` flags, e.g. `--channels 1-24` for an NVR that can't list its channels. |
| `KOZ_RUN_ARGS` | | Extra `koz-agent run` flags (`--device`, `--model`, `--budget`, `--max-fps`). |
| `KOZ_UV_ARGS` | | Extra `uv run` flags for the box (the GPU build of ONNX Runtime). |
| `KOZ_GPU` | found | `1`: the box's GPU build (`edge/koz/koz-gpu`, `.venv-gpu`); `0`: the CPU. By default the GPU when `nvidia-smi` answers. |
| `KOZ_RECORD` | `0` | `1` keeps the rolling recording of counter cameras (an H.264 encoder each); off for a show, clips then come from the NVR. |
| `KOZ_NO_BROWSER` | `0` | `1`: print the live wall's address instead of opening it. |
| `KOZ_MODEL` | `max` on the charger | The box's models: `max` (YOLOX-s on every camera, YOLOX-m at the counters; chosen on the charger with a GPU), `auto` (YOLOX-tiny, YOLOX-s at the counters; on battery), `tiny` or `s`. |
| `KOZ_RECORD_CHANNELS`, `KOZ_RECORD_ARGS` | | `record`'s channels when none are given, and extra `koz-agent nvr record` flags (`--main`, `--out`). |
| `KOZ_OWNER_TG` | `1001` | The demo owner the dashboard signs in as. |
| `KOZ_COMPANY`, `KOZ_BOX_NAME`, `KOZ_BOX_HOME` | | A test run (a fake NVR) kept apart from the real company, box and NVR login. |

## Notes

- `config.settings.laptop` is the development settings plus WhiteNoise, so gunicorn serves the
  built dashboard (`VITE_DEV_LOGIN=1` keeps the development sign-in in it; `?tg=<id>` signs in at
  once) and the static files. The backend still answers the development sign-in only with DEBUG and
  `DASHBOARD_DEV_LOGIN` on.
- `manage.py koz_laptop` refuses to run without DEBUG.
- The NVR's password lives only in the box's secret store on the laptop (`~/.local/share/daybook-koz`).
- Zones (queue, staff, entrance line) are drawn per camera in Ko‘z → Cameras → Zones; without them
  the wall still boxes every person, with how long they have been in the picture.
