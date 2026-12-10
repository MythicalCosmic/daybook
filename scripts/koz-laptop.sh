#!/usr/bin/env bash
# Ko‘z on one laptop: Daybook (the backend and the built dashboard) and the Ko‘z box on this PC,
# for showing Ko‘z on site without installing anything at the pharmacy.
#
#   scripts/koz-laptop.sh start    the real cameras: the NVR at $KOZ_NVR (192.168.0.250)
#   scripts/koz-laptop.sh sim      the generated pharmacy (24 cameras), no cameras needed
#   scripts/koz-laptop.sh nvr      type the NVR's login (again)
#   scripts/koz-laptop.sh record   a few minutes of some cameras to MP4 (koz record 5 6,9)
#   scripts/koz-laptop.sh status   what runs, the cameras, the addresses
#   scripts/koz-laptop.sh open     the live wall in the browser
#   scripts/koz-laptop.sh logs     follow the logs
#   scripts/koz-laptop.sh stop     stop the box and Daybook (the data stays)
#
# docs/KOZ-LAPTOP.md has the details and the settings.
#
# Everything stays on this PC: Postgres and Redis in Docker, Daybook on http://127.0.0.1:28000,
# the box's status page on http://127.0.0.1:8737. Pictures go from the box straight to the
# browser (docs/KOZ.md §12). The dashboard signs in as the demo owner (Telegram id 1001) through
# the development login, so .env must have DJANGO_DEBUG and DASHBOARD_DEV_LOGIN on and no real
# bot tokens (TELEGRAM_DRY_RUN=true).
set -euo pipefail

ROOT="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/daybook-koz-laptop"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
BACKEND="http://127.0.0.1:28000"
STATUS="http://127.0.0.1:8737"
OWNER_TG="${KOZ_OWNER_TG:-1001}"
KOZ_NVR="${KOZ_NVR:-192.168.0.250}"
# The Wi-Fi with the cameras, only for the hint when the NVR doesn't answer (set it in a local
# wrapper; site details stay out of the repository).
KOZ_WIFI="${KOZ_WIFI:-}"
# The NVR's web (ISAPI) and RTSP ports; only a test NVR needs others.
KOZ_NVR_PORT="${KOZ_NVR_PORT:-80}"
KOZ_RTSP_PORT="${KOZ_RTSP_PORT:-554}"
# Extra `koz-agent nvr set` flags, e.g. "--channels 1-24" for an NVR that can't list its channels.
KOZ_NVR_ARGS="${KOZ_NVR_ARGS:-}"
# Extra arguments for `koz-agent run` and for uv.
KOZ_RUN_ARGS="${KOZ_RUN_ARGS:-}"
KOZ_UV_ARGS="${KOZ_UV_ARGS:-}"
# The box uses ONNX Runtime's GPU build (edge/koz/koz-gpu, its own .venv-gpu) when an NVIDIA GPU
# answers; KOZ_GPU=0 forces the CPU, KOZ_GPU=1 the GPU.
if [[ -z "${KOZ_GPU:-}" ]]; then
	if nvidia-smi -L >/dev/null 2>&1; then KOZ_GPU=1; else KOZ_GPU=0; fi
fi
if [[ "$KOZ_GPU" == 1 ]]; then
	export UV_PROJECT_ENVIRONMENT="$ROOT/edge/koz/.venv-gpu"
	KOZ_UV_ARGS="--no-group cpu --group gpu $KOZ_UV_ARGS"
fi
# The rolling recording of counter cameras costs an H.264 encoder per camera: off for a show
# (KOZ_RECORD=1 keeps it; clips then come from the box instead of the NVR).
[[ "${KOZ_RECORD:-0}" == 1 ]] || KOZ_RUN_ARGS="--no-record $KOZ_RUN_ARGS"
mkdir -p "$STATE"

bold=$'\e[1m' dim=$'\e[2m' green=$'\e[32m' yellow=$'\e[33m' red=$'\e[31m' off=$'\e[0m'
say() { printf '%s\n' "${bold}Ko‘z${off} · $*"; }
ok() { printf '  %s✓%s %s\n' "$green" "$off" "$*"; }
warn() { printf '  %s!%s %s\n' "$yellow" "$off" "$*"; }
die() {
	printf '  %s✗ %s%s\n' "$red" "$*" "$off" >&2
	exit 1
}

# KOZ_COMPANY, KOZ_BOX_NAME and KOZ_BOX_HOME point a test run (a fake NVR) elsewhere, so it never
# touches the real box's login or the real company's cameras.
mode_company() { [[ -n "${KOZ_COMPANY:-}" ]] && echo "$KOZ_COMPANY" && return; [[ "$1" == sim ]] && echo "Ko‘z sinov dorixonasi" || echo "911 Dorixona"; }
mode_home() { [[ -n "${KOZ_BOX_HOME:-}" ]] && echo "$KOZ_BOX_HOME" && return; [[ "$1" == sim ]] && echo "$DATA/daybook-koz-sim" || echo "$DATA/daybook-koz"; }
BOX_NAME="${KOZ_BOX_NAME:-Asosiy qutisi}"

manage() { (cd "$ROOT" && env -u UV_PROJECT_ENVIRONMENT uv run --frozen --quiet backend/manage.py "$@"); }
# shellcheck disable=SC2086 # KOZ_UV_ARGS holds several words on purpose
agent() { (cd "$ROOT/edge/koz" && KOZ_HOME="$BOX_HOME" uv run --frozen --quiet $KOZ_UV_ARGS koz-agent "$@"); }
helper() { python3 -I "$ROOT/scripts/koz_laptop_helper.py" "$@"; }

running() { [[ -f "$STATE/$1.pid" ]] && kill -0 "$(cat "$STATE/$1.pid")" 2>/dev/null; }
stop_one() {
	if running "$1"; then
		local pid
		pid="$(cat "$STATE/$1.pid")"
		kill -- "-$pid" 2>/dev/null || kill "$pid" 2>/dev/null || true
		for _ in $(seq 1 40); do kill -0 "$pid" 2>/dev/null || break; sleep 0.25; done
		kill -9 -- "-$pid" 2>/dev/null || true
		ok "stopped $1"
	fi
	rm -f "$STATE/$1.pid"
}
start_bg() { # name, then the command; its own process group, so stop takes all of it
	local name="$1"
	shift
	setsid "$@" >>"$STATE/$name.log" 2>&1 </dev/null &
	echo $! >"$STATE/$name.pid"
}
wait_url() { # url, seconds
	for _ in $(seq 1 "$2"); do
		curl -fs -o /dev/null --max-time 2 "$1" && return 0
		sleep 1
	done
	return 1
}

# --- the parts ------------------------------------------------------------------------------

check_tools() {
	for tool in docker uv npm curl python3 setsid; do
		command -v "$tool" >/dev/null || die "$tool is missing"
	done
	[[ -f "$ROOT/.env" ]] || die "$ROOT/.env is missing (copy .env.example; DEBUG and DASHBOARD_DEV_LOGIN on)"
	grep -qE '^DASHBOARD_DEV_LOGIN=true' "$ROOT/.env" || die ".env needs DASHBOARD_DEV_LOGIN=true"
	grep -qE '^TELEGRAM_DRY_RUN=true' "$ROOT/.env" || die ".env needs TELEGRAM_DRY_RUN=true (never real bots here)"
}

database_up() {
	docker info >/dev/null 2>&1 || die "Docker isn't running (start it: systemctl start docker)"
	(cd "$ROOT" && docker compose up -d db redis >/dev/null 2>&1) || die "docker compose up failed"
	for _ in $(seq 1 60); do
		(cd "$ROOT" && docker compose exec -T db pg_isready -U trello -q) 2>/dev/null && {
			ok "Postgres and Redis"
			return
		}
		sleep 1
	done
	die "Postgres didn't start"
}

dashboard_built() { # a build with the development sign-in kept (VITE_DEV_LOGIN=1), once
	local dist="$ROOT/dashboard/dist" mark="$ROOT/dashboard/dist/.koz-laptop"
	if [[ -f "$mark" && -f "$dist/index.html" ]] &&
		[[ -z "$(find "$ROOT/dashboard/src" "$ROOT/dashboard/index.html" -newer "$mark" -print -quit)" ]]; then
		ok "dashboard (built)"
		return
	fi
	say "building the dashboard (a minute)…"
	(cd "$ROOT/dashboard" && { [[ -d node_modules ]] || npm ci --no-audit --no-fund >>"$STATE/build.log" 2>&1; } &&
		VITE_DEV_LOGIN=1 npm run build >>"$STATE/build.log" 2>&1) || die "the dashboard build failed: $STATE/build.log"
	touch "$mark"
	ok "dashboard built"
	# WhiteNoise lists the dashboard's files when Daybook starts, so a running one must restart.
	if running backend; then
		stop_one backend
	elif curl -fs -o /dev/null --max-time 2 "$BACKEND/health/"; then
		warn "restart the Daybook already running on $BACKEND, so it serves the new dashboard"
	fi
}

backend_up() {
	if curl -fs -o /dev/null --max-time 2 "$BACKEND/health/"; then
		ok "Daybook already running on $BACKEND"
		return
	fi
	(cd "$ROOT" && [[ -d .venv ]] || env -u UV_PROJECT_ENVIRONMENT uv sync --frozen --quiet) || die "uv sync failed"
	manage migrate --noinput >>"$STATE/backend.log" 2>&1 || die "migrate failed: $STATE/backend.log"
	if ! manage shell -c "from apps.accounts.models import User; import sys; sys.exit(0 if User.objects.filter(telegram_id=$OWNER_TG).exists() else 1)" 2>/dev/null; then
		say "first run: building the demo pharmacies (a few minutes)…"
		manage seed_demo --reset >>"$STATE/backend.log" 2>&1 || die "seed_demo failed: $STATE/backend.log"
	fi
	start_bg backend env -u UV_PROJECT_ENVIRONMENT -C "$ROOT/backend" DJANGO_SETTINGS_MODULE=config.settings.laptop \
		GUNICORN_BIND=127.0.0.1:28000 GUNICORN_WORKERS=3 GUNICORN_THREADS=6 DB_CONN_MAX_AGE=0 \
		uv run --frozen gunicorn -c config/gunicorn.conf.py config.wsgi
	wait_url "$BACKEND/health/" 60 || die "Daybook didn't start: $STATE/backend.log"
	ok "Daybook on $BACKEND"
}

company_setup() { # mode → sets COMPANY_ID, BOX_ID; pairs the box with this Daybook if needed
	local company info paired_to
	company="$(mode_company "$1")"
	# --close-open: alerts left open by the box's last run close (no Celery beat on a laptop).
	info="$(manage koz_laptop setup --company "$company" --box "$BOX_NAME" --owner-tg "$OWNER_TG" --close-open --json)" ||
		die "koz_laptop setup failed (is the demo owner $OWNER_TG there? run: make demo)"
	COMPANY_ID="$(helper get company <<<"$info")"
	BOX_ID="$(helper get box <<<"$info")"
	paired_to="$(helper paired "$BOX_HOME/agent.json")"
	if [[ "$paired_to" != "$BACKEND|$BOX_ID" ]]; then
		local code
		code="$(manage koz_laptop setup --company "$company" --box "$BOX_NAME" --owner-tg "$OWNER_TG" --pair --json | helper get code)" ||
			die "no pairing code from Daybook"
		agent pair "$BACKEND" "$code" | sed 's/^/    /' || die "pairing failed"
	fi
	ok "$company · box $BOX_ID paired"
}

nvr_answers() { # a few tries: on Wi-Fi the first contact can take seconds (ARP, power saving)
	local try
	for try in 1 2 3 4 5; do
		((try > 1)) && sleep 1
		ping -c 1 -W 1 "$KOZ_NVR" >/dev/null 2>&1 || true
		timeout 3 bash -c "</dev/tcp/$KOZ_NVR/$KOZ_NVR_PORT" 2>/dev/null && return 0
		((try == 1)) && printf '    waiting for the NVR at %s…\n' "$KOZ_NVR"
	done
	return 1
}

nvr_login() { # asks for the login if the box has none for $KOZ_NVR (or when forced)
	local force="${1:-}"
	if [[ -z "$force" ]] && agent nvr list 2>/dev/null | grep -q "^$KOZ_NVR:" &&
		! agent nvr list 2>/dev/null | grep "^$KOZ_NVR:" | grep -q "wrong login"; then
		ok "NVR $KOZ_NVR (login saved)"
		return
	fi
	if ! nvr_answers; then
		local wifi ip
		wifi="$(nmcli -t -f ACTIVE,SSID dev wifi 2>/dev/null | sed -n 's/^yes://p' | head -1 || true)"
		ip="$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | head -1 || true)"
		warn "the NVR at $KOZ_NVR doesn't answer (this laptop: Wi-Fi ${wifi:-none}, address ${ip:-none})."
		warn "Join the pharmacy's network with the cameras${KOZ_WIFI:+ (Wi-Fi \"$KOZ_WIFI\")} and run this again,"
		warn "or show the generated pharmacy: koz sim"
		exit 1
	fi
	say "the NVR's login (it is tried once and kept on this laptop only)"
	# shellcheck disable=SC2086 # extra flags, split on purpose
	agent nvr set "$KOZ_NVR" --port "$KOZ_NVR_PORT" --rtsp-port "$KOZ_RTSP_PORT" $KOZ_NVR_ARGS </dev/tty ||
		die "the NVR login was not saved"
}

box_up() { # mode
	stop_one box
	[[ -f "$STATE/box.log" ]] && mv -f "$STATE/box.log" "$STATE/box.log.1"
	local args=(run --port 8737)
	[[ "$1" == sim ]] && args+=(--scene demo --sim-cameras 24)
	# On the charger with a GPU: the most accurate models (YOLOX-s on every camera, YOLOX-m on the
	# counters). KOZ_MODEL=auto|tiny|s|max chooses, e.g. KOZ_MODEL=auto for the lighter models.
	local model="${KOZ_MODEL:-}"
	if [[ -z "$model" && "$1" != sim && "$KOZ_GPU" == 1 ]]; then
		[[ "$(cat /sys/class/power_supply/A*/online 2>/dev/null | head -1 || true)" == 0 ]] || model=max
	fi
	if [[ -n "$model" ]]; then
		args+=(--model "$model")
		[[ "$model" == max ]] && ok "on the charger: the most accurate models (YOLOX-s everywhere, YOLOX-m at the counters)"
	fi
	# shellcheck disable=SC2206 # extra flags, split on purpose
	args+=($KOZ_RUN_ARGS)
	(cd "$ROOT/edge/koz" && start_bg box env KOZ_HOME="$BOX_HOME" uv run --frozen $KOZ_UV_ARGS koz-agent "${args[@]}")
	# The first start downloads the models (157 MB) and every start measures the GPU: up to minutes.
	local waited=0 last=""
	until curl -fs -o /dev/null --max-time 2 "$STATUS/api/status"; do
		if ! running box; then
			tail -n 5 "$STATE/box.log" | sed 's/^/    /'
			die "the box stopped: $STATE/box.log"
		fi
		[[ "$waited" -ge 240 ]] && die "the box didn't start in 4 minutes: $STATE/box.log"
		now="$(grep -oE 'downloading the [A-Za-z0-9-]+ model|measured [a-z]+-[a-z]+' "$STATE/box.log" 2>/dev/null | tail -1 || true)"
		[[ -n "$now" && "$now" != "$last" ]] && printf '    %s…\n' "$now" && last="$now"
		sleep 2
		waited=$((waited + 2))
	done
	ok "the box on $STATUS"
}

cameras_first_time() { # mode; switches the cameras on the first time they arrive
	local listing count enabled apply=()
	for _ in $(seq 1 90); do
		listing="$(manage koz_laptop cameras --company "$COMPANY_ID" --json)" || die "koz_laptop cameras failed"
		count="$(helper count all <<<"$listing")"
		[[ "$count" -gt 0 ]] && break
		sleep 2
	done
	[[ "$count" -gt 0 ]] || {
		warn "no cameras yet; see scripts/koz-laptop.sh logs"
		return
	}
	enabled="$(helper count enabled <<<"$listing")"
	if [[ "$enabled" -eq 0 ]]; then
		if [[ "$1" == sim ]]; then
			(cd "$ROOT/edge/koz" && uv run --frozen --quiet $KOZ_UV_ARGS python -c \
				'import json; from koz_agent.scene import suggest_zones; print(json.dumps(suggest_zones(24)))') \
				>"$STATE/sim-zones.json" 2>/dev/null && apply=(--apply "$STATE/sim-zones.json")
		fi
		manage koz_laptop cameras --company "$COMPANY_ID" --enable-all --roles "${apply[@]}" --json >/dev/null
		ok "$count cameras switched on"
	else
		ok "$count cameras ($enabled on)"
	fi
}

live_url() { echo "$BACKEND/dashboard/dev/login?tg=$OWNER_TG&next=/c/$COMPANY_ID/vision/live"; }

open_browser() {
	local url
	url="$(live_url)"
	# KOZ_NO_BROWSER=1: only print the address (a test run, or a PC without a screen).
	[[ "${KOZ_NO_BROWSER:-0}" == 1 ]] || (xdg-open "$url" >/dev/null 2>&1 &) || true
	ok "live wall: $url"
}

laptop_hints() { # what spoils a show: the battery, a weak Wi-Fi (every camera drops at once)
	local ac battery wifi signal
	ac="$(cat /sys/class/power_supply/A*/online 2>/dev/null | head -1 || true)"
	if [[ "$ac" == 0 ]]; then
		battery="$(cat /sys/class/power_supply/BAT*/capacity 2>/dev/null | head -1 || true)"
		warn "on battery${battery:+ ($battery%)}: plug the charger in (on battery the laptop is slower and the Wi-Fi saves power; \`koz\` again then turns the most accurate models on)"
	fi
	wifi="$(nmcli -t -f ACTIVE,SSID,SIGNAL dev wifi 2>/dev/null | sed -n 's/^yes://p' | head -1 || true)"
	signal="${wifi##*:}"
	if [[ -n "$wifi" && "$signal" =~ ^[0-9]+$ && "$signal" -lt 45 ]]; then
		warn "weak Wi-Fi (${wifi%:*}, $signal%): move closer to the router or use a network cable"
	fi
}

show_status() {
	if curl -fs -o /dev/null --max-time 2 "$BACKEND/health/"; then ok "Daybook on $BACKEND"; else warn "Daybook is not running"; fi
	if curl -fs --max-time 2 "$STATUS/api/status" -o "$STATE/status.json"; then
		helper status "$STATE/status.json"
	else
		warn "the box is not running"
	fi
	laptop_hints
}

# --- commands -------------------------------------------------------------------------------

cmd="${1:-start}"
case "$cmd" in
start | sim)
	mode=real
	[[ "$cmd" == sim ]] && mode=sim
	BOX_HOME="$(mode_home "$mode")"
	check_tools
	say "starting ($mode) · logs in $STATE"
	database_up
	dashboard_built
	backend_up
	company_setup "$mode"
	[[ "$mode" == real ]] && nvr_login
	box_up "$mode"
	cameras_first_time "$mode"
	open_browser
	laptop_hints
	printf '    %skeep the lid open while it runs: a closed lid puts the laptop to sleep and every camera drops%s\n' "$dim" "$off"
	say "ready. ${dim}scripts/koz-laptop.sh status · logs · stop${off}"
	;;
record)
	# a few minutes of some cameras to MP4 on this laptop, for tuning: koz record [minutes] [channels]
	BOX_HOME="$(mode_home real)"
	channels="${3:-${KOZ_RECORD_CHANNELS:-}}"
	[[ -n "$channels" ]] || die "which cameras? e.g. koz record 5 6,9 (5 minutes of channels 6 and 9)"
	# shellcheck disable=SC2086 # extra flags, split on purpose
	agent nvr record --minutes "${2:-5}" --channels "$channels" ${KOZ_RECORD_ARGS:-}
	;;
nvr)
	BOX_HOME="$(mode_home real)"
	nvr_login force
	running box && warn "restart the box to use it: scripts/koz-laptop.sh start"
	;;
status) show_status ;;
open)
	BOX_HOME="$(mode_home real)"
	COMPANY_ID="$(manage koz_laptop setup --company "$(mode_company "${2:-real}")" --owner-tg "$OWNER_TG" --json | helper get company)"
	open_browser
	;;
logs) tail -n 50 -F "$STATE/box.log" "$STATE/backend.log" ;;
stop)
	stop_one box
	stop_one backend
	say "stopped (Postgres and Redis keep running in Docker; the data stays)"
	;;
*)
	sed -n '2,14p' "$0" | sed -E 's/^# ?//'
	exit 2
	;;
esac
