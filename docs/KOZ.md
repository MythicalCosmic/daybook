# Ko‘z: the pharmacy's cameras start thinking

Ko‘z ("eye") turns the cameras a pharmacy already has into a sensor for Daybook. A small agent on a
PC at the pharmacy reads the camera streams, finds people with a local detector, and sends Daybook
only numbers, alerts and, on request, pictures and short clips. Daybook joins that with what only
it knows: who is on shift (attendance, Face ID) and what was sold (sales). Then it alerts the right
person and shows the owner things no camera system can show on its own:

> 18:00–19:00: 61 people came in and 34 bought. The queue reached 6 while only one pharmacist was
> at the counter: 27 left without buying.

This file is the contract between the three parts. The backend, the agent and the dashboard
follow it exactly; anything not written here is each part's own business.

## 1. Pieces

```
cameras ──RTSP──▶ NVR ──RTSP / ISAPI──▶ Ko‘z agent (Windows or Linux PC at the pharmacy)
                                          │ detector (YOLOX, ONNX, CPU), tracker, zones
                                          │ local status page http://127.0.0.1:8737
                                          │ rolling recorder of counter cameras
                                          ├──HTTPS──▶ Daybook  /api/v1/devices/koz/…
                                          └──SRT (only while watched)──▶ video relay ──WebRTC──▶ browser (§13)
                                                        │  apps/vision: stats, alerts, clips
                                                        ├──▶ employee and owner bots (alerts with a photo)
                                                        └──▶ dashboard  /c/<id>/vision…
```

- **Agent**: `edge/koz/` in this repo, its own Python project (Python 3.12–3.13, uv), command
  `koz-agent`. One agent per pharmacy (branch). It sends video only while someone watches it
  live, through Daybook's video relay (§13), and never records anything off the PC.
- **Backend**: the Django app `apps/vision` (label `vision`).
- **Dashboard**: the module `dashboard/src/modules/vision`, sidebar entry **Ko‘z**.

## 2. Names

- Product name: **Ko‘z** in every language (U+2018 in o‘). Subtitle: uz "Kamera tahlili",
  ru "Аналитика камер", en "Camera insights".
- Company feature (module switch): `vision`, label "Ko‘z (camera insights)". No dependencies;
  receipts and conversion need the `sales` module and attendance numbers need attendance, and
  without them those values are `null`.
- Permissions:
  - `vision.view`: "See Ko‘z: visitors, queues, conversion and alerts with photos"
  - `vision.video`: "Watch the cameras live and open video receipts"
  - `vision.manage`: "Set up Ko‘z boxes, cameras, zones and alert rules"
- The agent is called a **Ko‘z box** in the UI (uz "Ko‘z qutisi", ru "Ko‘z-бокс"), even when it is
  software on an existing PC.

## 3. Wire rules (both APIs)

- JSON bodies, UTF-8. Times are ISO 8601 in UTC with `Z` (`2026-11-23T16:31:00Z`); the server turns
  them into the company's time zone for days and hours.
- Camera `key`: the agent's stable name for a camera, `^[a-z0-9:_-]{1,64}$`: `nvr:3` (NVR
  channel 3), `rtsp:<slug>`, `webcam:0`, `file:<slug>`, `sim:<slug>` (the generated scene).
- Coordinates in zones and boxes are **normalized** to 0..1 of the frame (x to the right, y down),
  so they survive a resolution change.
- Errors: `{"detail": "...", "code": "..."}` with 400/401/403/404/409/413/422.

## 4. Zones

A camera has up to 8 zones, stored as a JSON list on the camera:

```json
[
  {"id": "q1", "kind": "queue", "points": [[0.12, 0.55], [0.62, 0.55], [0.70, 0.98], [0.05, 0.98]]},
  {"id": "s1", "kind": "staff", "points": [[0.10, 0.20], [0.80, 0.20], [0.80, 0.45], [0.10, 0.45]]},
  {"id": "l1", "kind": "line",  "points": [[0.10, 0.60], [0.90, 0.62]], "in": "left"},
  {"id": "f1", "kind": "floor", "points": [[0, 0], [1, 0], [1, 1], [0, 1]]},
  {"id": "m1", "kind": "mask",  "points": [[0.85, 0.0], [1.0, 0.0], [1.0, 0.3], [0.85, 0.3]]}
]
```

- `id`: `^[a-z0-9_-]{1,16}$`, unique on the camera.
- `queue`: where customers stand waiting at the counter. Polygon, 3–24 points.
- `staff`: behind the counter, where pharmacists stand. Polygon.
- `line`: an entrance line, exactly 2 points A→B. `in` is `left` or `right`: the side of the
  directed line A→B that is inside the pharmacy, **named as people see the picture**: walking
  from A to B, `left` is your left hand. Because y grows downwards, `left` is where
  (B − A) × (P − A) = (bx − ax)(py − ay) − (by − ay)(px − ax) is **negative** and `right` where it
  is positive. Example: for A = (0.10, 0.60) → B = (0.90, 0.62), drawn left to right, `left` is the
  side above the line. The zone editor's arrow points to the `in` side. A person whose track
  crosses from outside to inside counts as `entered`, the other way as `exited`.
- `floor`: an area for counting people (occupancy).
- `mask`: blacked out in every picture the agent sends (snapshots, live frames, alert photos),
  and detections inside it are ignored. Clips cut from the NVR are not masked (documented in the UI).
- A person's position is the **foot point**: the bottom centre of their box (or the lowest
  visible part, such as at a counter). Zones are drawn where feet are.
- Validation (backend, PATCH): known kinds, point counts, every coordinate within 0..1, at most
  8 zones, unique ids. A camera may have several lines; their counts add up.

**Staff by their uniform** (`staff_uniform`, §6.7, off by default). Staff are the people in a
staff zone. With a uniform set, a person also counts as staff outside the staff zones when the
clothing on their upper body matches the uniform, judged over several looks at them: the main
colour is clearly present and, when `staff_uniform_extra` is set, the two colours together cover
most of the upper body. Such a person is never counted in a queue and gets no wait timer, counts
as staff for `unattended` (nobody at the counter, §5.8), and their crossings of an entrance line
are not counted as visitors. Only the colours of clothes are used: no faces, and nobody is
identified.

Roles of a camera: `counter`, `entrance`, `floor`, `storeroom`, `other`. A new camera starts as
`other` with `enabled: false`. The agent analyses only enabled cameras; it sends snapshots of
every camera so the owner can set them up.

## 5. Device API (agent ↔ Daybook), mounted at `/api/v1/devices/koz/`

Every call except `pair/` sends `Authorization: Bearer koz_<40 url-safe chars>`. Daybook stores only
the SHA-256 of the token. A wrong or revoked token gets 401 with `code: "revoked"`, and the agent
then backs off to one try every 10 minutes. Size limits: JPEG ≤ 1.5 MB, MP4 ≤ 40 MB,
≤ 2,000 stat rows per call.

### 5.1 `POST pair/` (no token)

The owner creates a box in the dashboard and gets a pairing code such as `KOZ-7F3K-92QD`
(8 Crockford base32 characters, shown once, valid 15 minutes, single use, stored hashed, one
active code per box; a new code replaces the old one).

```json
→ {"code": "KOZ-7F3K-92QD", "host": {"hostname": "KASSA-PC", "os": "Windows 11", "version": "0.1.0"}}
← 200 {"token": "koz_…", "agent": {"id": 4, "name": "Asosiy qutisi",
        "company": {"id": 1, "name": "Oydin Farm"}, "branch": {"id": 1, "name": "Asosiy"}},
        "server_time": "2026-11-23T16:31:05Z"}
← 400 {"code": "bad_code"}            (unknown, used or expired; 10 tries per IP per 10 minutes)
```

Pairing again (a new code) issues a new token and revokes the old one.

### 5.2 `GET config/`

```json
{
  "config_version": "9f2c1a",
  "agent": {"id": 4, "name": "Asosiy qutisi", "branch": {"id": 1, "name": "Asosiy"},
            "timezone": "Asia/Tashkent"},
  "rules": {"queue_people": 3, "queue_wait_s": 120, "unattended_s": 90, "clear_after_s": 15,
            "analysis_fps": 2, "live_fps": 2, "privacy_blur": false, "alert_photo": true,
            "record_counter": true, "record_hours": 24,
            "staff_uniform": "white", "staff_uniform_extra": "beige"},
  "cameras": [{"id": 11, "key": "nvr:3", "name": "Kassa 1", "role": "counter", "enabled": true,
               "zones": [], "register_id": 2}],
  "snapshot_requested": ["nvr:3"]
}
```

`config_version` is a short hash of everything else, so the agent re-reads only when it changes.
`staff_uniform` is the uniform's main colour and `staff_uniform_extra` an optional second one: each
a colour of §6.7, or `""` when unset (no uniform; no second colour). With a uniform, staff are also
known by their clothes (§4).

### 5.3 `POST cameras/` (inventory)

```json
→ {"cameras": [{"key": "nvr:3", "name": "Kassa 1", "source": "nvr", "channel": 3,
                "w": 1920, "h": 1080, "online": true}]}
← {"cameras": [{"key": "nvr:3", "id": 11}]}
```

Upsert by `(agent, key)`. New cameras: role `other`, `enabled: false`, the agent's name. Later
calls update source, size and `online`, and the name only while the owner hasn't renamed it.
Cameras missing from the list are marked offline, never deleted. `source`: `nvr`, `rtsp`,
`webcam`, `file`, `sim`.

### 5.4 `POST cameras/<key>/snapshot/`

Multipart `image`: a full JPEG frame, masked, not annotated. 204. Sent at start, every 10 minutes
per camera, and soon after the key appears in `snapshot_requested` or `jobs.snapshots`.

### 5.5 `POST live/` (every 5 s)

```json
→ {"at": "2026-11-23T16:31:05Z",
   "agent": {"version": "0.1.0", "fps": 7.8, "cpu": 23},
   "cameras": [{"key": "nvr:3", "online": true, "fps": 2.0, "people": 3, "queue": 2,
                "staff": 1, "wait_s": 45, "error": null}]}
← {"config_version": "9f2c1a", "watch": ["nvr:3"], "jobs": 0, "server_time": "…",
   "video": [{"key": "nvr:3", "url": "srt://…"}]}
```

`people`: persons in the frame outside masks; `queue`: persons in queue zones (someone in the
staff uniform never is, §4); `staff`: persons in staff zones and, with `staff_uniform`, persons in
the uniform anywhere in the picture (§4); someone hidden for a moment still counts in both (§12.5);
`wait_s`: the longest current wait in a queue zone, whole seconds. Daybook keeps this in the cache for 30 s and updates `last_seen_at` at
most once a minute. `watch` lists the cameras someone is watching live (5.6). `jobs > 0` tells the
agent to call `jobs/` now. A box that can send video reports `"agent": {…, "video": true}`; then
`video` lists the cameras someone watches as video (`video/` in the last 6 s), each with the
address to publish it to (§13.3).
While any camera is in `watch` or `video` the box calls `live/` every 2 s instead of 5.

### 5.6 `POST frames/<key>/` (only while watched)

Multipart `image` (JPEG ≤ 400 KB, ≤ 960 px wide, masked, **not** annotated: the dashboard draws
the boxes) and `meta` (a JSON string):

```json
{"at": "2026-11-23T16:31:05.400Z", "w": 960, "h": 540,
 "people": [{"track": 17, "box": [0.31, 0.22, 0.12, 0.55], "role": "customer", "zone": "q1",
             "wait_s": 45}]}
```

`box` is `[x, y, w, h]`, normalized. `role`: `staff` inside a staff zone or, with
`rules.staff_uniform`, wearing the uniform (§4); otherwise `customer`. `zone`: the zone id the
foot point is in, or null. `wait_s` only for a customer inside a queue zone. At most
`rules.live_fps` frames a second per camera. Daybook keeps only the latest frame per camera, in
the cache for 10 s, and never stores frames. 204.

For a camera in `video` (§13.3) but not in `watch`, the box sends `meta` alone, without `image`,
after each analysis and at most 4 times a second: the boxes drawn over the video.

### 5.7 `POST stats/` (every minute)

```json
→ {"minutes": [{"key": "nvr:3", "minute": "2026-11-23T16:31:00Z", "frames": 118,
                "people_avg": 2.4, "people_max": 5, "entered": 0, "exited": 0,
                "queue_avg": 1.6, "queue_max": 3, "wait_max_s": 75, "staff_seconds": 60}]}
← {"stored": 1, "skipped": []}
```

Upsert by `(camera, minute)`, so a retry is harmless. `staff_seconds` (0–60): seconds of that
minute with at least one staff member in view (in a staff zone or, with `staff_uniform`, in the
uniform, §4). Unknown keys and minutes older than 7 days are
returned in `skipped`. The agent sends each minute once it closes and keeps unsent minutes on disk
for up to 7 days.

### 5.8 `POST events/` (alerts)

Multipart `event` (a JSON string) and, on `start`, an optional `image`: an annotated JPEG (boxes,
zones, waiting times, heads blurred when `privacy_blur`, masks applied).

```json
{"event_id": "1b9e…", "incident_id": "77c2…", "kind": "queue", "phase": "start",
 "key": "nvr:3", "at": "2026-11-23T16:31:05Z", "started_at": "2026-11-23T16:31:05Z",
 "queue": 3, "wait_s": 130, "staff": 0, "peak_queue": 3, "peak_wait_s": 130}
← {"alert_id": 123, "state": "open"}
```

- `kind`: `queue` or `unattended`. `phase`: `start`, `update` (at most once a minute while open)
  or `end`. `event_id` (uuid4) is unique per call and makes it idempotent; `incident_id` (uuid4)
  ties the phases of one incident together.
- **queue**: at least `queue_people` people in the queue zones and the longest wait at least
  `queue_wait_s`, for 5 s in a row → `start`. It ends after `clear_after_s` with either below
  the threshold.
- **unattended**: at least one person in a queue zone and nobody in the staff zones for
  `unattended_s` → `start`. It ends after `clear_after_s` with someone in a staff zone or nobody
  waiting. With `staff_uniform`, someone in the uniform counts as staff here too (§4).
- Only `counter` cameras with the zones a rule needs raise alerts.
- An `end` or `update` for an unknown incident returns `{"alert_id": null}` and does nothing.

### 5.9 `GET jobs/`

```json
← {"clips": [{"id": 55, "key": "nvr:3", "start": "2026-11-23T16:30:50Z", "end": "2026-11-23T16:31:10Z"}],
   "snapshots": ["nvr:3"]}
```

Returned clips become `fetching`. If no video arrives within 5 minutes, the clip is offered
again, up to 3 times, then it fails with `agent_timeout`.

### 5.10 `POST clips/<id>/`

Multipart `video` (MP4, H.264, faststart, ≤ 60 s, ≤ 40 MB), `poster` (JPEG) and `meta`
`{"duration_s": 20.0, "source": "recorder" | "nvr", "w": 1280, "h": 720}` → 204. Or a JSON body
`{"failed": "not_recorded" | "camera_offline" | "nvr_error" | "too_old", "detail": "…"}` → 204.
The agent cuts a clip only after its `end` has passed. It uses its own recorder when it covers the
window, and otherwise the NVR's recording.

## 6. Owner API, mounted at `/api/v1/owner/companies/<company_id>/vision/`

Every endpoint needs the `vision` module on and at least `vision.view`, unless a stronger
permission is named. Members without `branches.all` see only their branches, as everywhere.
Lists are plain arrays unless they say `{count, results}` (`?page=N`).

### 6.1 `GET overview/?branch=<id>&day=YYYY-MM-DD`

`branch` omitted means every branch the caller sees; `day` defaults to today.

```json
{
  "day": "2026-11-23", "branch": {"id": 1, "name": "Asosiy"},
  "setup": {"agents": 1, "cameras": 4, "entrance": true, "counter": true},
  "agents": [{"id": 4, "name": "Asosiy qutisi", "branch_id": 1, "online": true,
              "last_seen_at": "…", "version": "0.1.0"}],
  "totals": {"visitors": 412, "receipts": 267, "conversion": 0.648, "conversion_note": null,
             "left": 145, "wait_avg_s": 38, "wait_max_s": 260, "alerts": 6,
             "unattended_minutes": 14,
             "compare": {"visitors": 380, "receipts": 251, "conversion": 0.661,
                         "label": "same_weekday_last_week"}},
  "hours": [{"hour": 9, "visitors": 31, "receipts": 22, "queue_max": 4, "wait_max_s": 140,
             "staff_avg": 1.4, "staff_checked_in": 2, "unattended_minutes": 0}],
  "insights": [{"kind": "lost_peak", "severity": "warn", "hour": 18,
                "text": "18:00–19:00: 61 kishi kirdi, 34 kishi xarid qildi. …"}],
  "open_alerts": [Alert]
}
```

- `visitors`: the sum of `entered` on `entrance` cameras; null without one.
- `receipts`: non-voided sales whose `sold_at` falls in the hour or day at that branch (returns
  are not receipts); null when the sales module is off.
- `conversion` = receipts / visitors when visitors > 0 and visitors ≥ receipts; otherwise null,
  with `conversion_note: "entrance_undercount"` when receipts exceed visitors.
- `left` = max(visitors − receipts, 0), or null.
- `staff_avg`: the average number of staff in view (in staff zones or the uniform; from `staff_seconds` and
  `people` stats); `staff_checked_in`: the members checked in at that branch during the hour (from
  attendance), or null.
- `hours` has all 24 hours; the dashboard trims empty edges.
- `insights`: deterministic sentences built by the server in the caller's language. Kinds:
  `lost_peak` (the hour with the most people leaving without buying, when it is at least 10 and
  the wait was long), `long_wait`, `unattended` (minutes with customers and nobody at the
  counter), `staff_gap` (people checked in but nobody at the counter), `good_day` (conversion up
  on the comparison). Severity: `info`, `warn`, `bad`, `good`. At most 4, most important first.

### 6.2 `GET live/?branch=<id>`

```json
{"at": "…", "today": {"visitors": 47, "receipts": 31},
 "cameras": [{"id": 11, "name": "Kassa 1", "role": "counter", "branch_id": 1, "online": true,
              "stale": false, "people": 3, "queue": 2, "staff": 1, "wait_s": 45, "fps": 2.0}],
 "open_alerts": [Alert]}
```

`stale`: no live report for 30 s. Polled every 5 s by the dashboard.

### 6.3 `GET cameras/<id>/frame/` (`vision.video`)

200 `{"at", "w", "h", "people": […as 5.6], "image_b64": "<JPEG base64>"}`, or 204 when there is no
fresh frame yet (or only the boxes of a video, §13). Every call marks the camera as watched for 15 s, which turns the agent's frames
on. Polled every 500 ms by the live view.

### 6.4 Cameras

- `GET cameras/?branch=` → `[Camera]`:
  `{id, key, name, role, enabled, branch: {id, name}, agent_id, source, channel, w, h, online,
   last_seen_at, zones, register: {id, name} | null, snapshot_url | null, snapshot_at}`
- `PATCH cameras/<id>/` (`vision.manage`): any of `name`, `role`, `enabled`, `zones`,
  `register_id`. Zones are validated as in §4.
- `POST cameras/<id>/snapshot/` (`vision.manage`) → 202; the agent sends a fresh one soon.
- `GET cameras/<id>/snapshot/` → the JPEG (`vision.video` or `vision.manage`).

### 6.5 Alerts

`Alert`: `{id, kind, state: "open" | "resolved", branch: {id, name}, camera: {id, name},
started_at, resolved_at, duration_s, peak_queue, peak_wait_s, acknowledged_by: {id, name} | null,
acknowledged_at, photo_url | null, clip: {id, state} | null}`. `kind` also has `agent_offline`.

- `GET alerts/?branch=&state=&kind=&from=&to=&page=` → `{count, results}`, newest first.
- `GET alerts/<id>/`.
- `POST alerts/<id>/clip/` (`vision.video`) → a Clip from 10 s before the start to the end (at
  most 60 s).

### 6.6 Clips (video receipts, `vision.video`)

`Clip`: `{id, state: "pending" | "fetching" | "ready" | "failed", reason: "sale" | "alert" |
"manual", camera: {id, name}, start, end, sale_id, alert_id, video_url, poster_url, duration_s,
failure, failure_text, created_at}`.

- `POST clips/` with `{"sale_id": 991}`: from 10 s before `sold_at` to 5 s after, on the camera
  whose `register_id` is the sale's register, else the branch's first enabled `counter` camera;
  409 `{"code": "no_camera"}` when there is none.
- `POST clips/` with `{"camera_id": 11, "at": "…", "before_s": 10, "after_s": 5}` (≤ 60 s).
- The same camera and window (±2 s) returns the existing clip.
- `GET clips/<id>/`, polled every 2 s until `ready` or `failed`.

### 6.7 `GET` / `PATCH settings/` (`vision.manage` to change)

`{queue_people (1–20, default 3), queue_wait_s (15–1800, 120), unattended_s (15–1800, 90),
clear_after_s (5–120, 15), cooldown_s (0–3600, 120), analysis_fps (1–5, 2), live_fps (1–4, 2),
privacy_blur (false), alert_photo (true), record_counter (true), record_hours (1–168, 24),
staff_uniform ("" = off), staff_uniform_extra ("" = none),
notify_on_shift (true), notify_managers (true), stats_keep_days (30–800, 400),
photos_keep_days (1–365, 30), clips_keep_days (1–365, 30)}`

The uniform's colours: `white`, `beige`, `light_blue`, `blue`, `green`, `turquoise`, `pink`,
`burgundy`. `staff_uniform_extra` needs a `staff_uniform` and differs from it, or the PATCH gets
400 on `staff_uniform_extra`; a PATCH may carry either colour alone, and the pair is checked as it
will be saved. What they mean: §4.

### 6.8 Ko‘z boxes (`vision.manage`)

- `GET agents/` → `[{id, name, branch: {id, name}, online, last_seen_at, version,
  host: {hostname, os} | null, paired, cameras, created_at}]`
- `POST agents/` `{name, branch_id}` → `{agent, pairing: {code, expires_at, command}}`, where
  `command` is the line to run on the PC: `koz-agent pair https://<host> KOZ-7F3K-92QD`.
- `POST agents/<id>/pairing/` → a new `pairing`.
- `DELETE agents/<id>/`: revokes the token; the box's cameras stay, offline, with their history.

### 6.9 `GET review/?day=&branch=` (`vision.video`)

Moments worth a look: voided sales and cash taken out of a till in a minute when the till's camera
saw nobody at the counter (`queue_max == 0` on that camera and minute).
`{"items": [{"kind": "void" | "payout", "at", "amount", "sale_id" | null,
"cash_movement_id" | null, "cashier": {id, name} | null, "camera": {id, name} | null,
"queue_max": 0, "clip": {id, state} | null}]}`

## 7. Alerts in Telegram

- **Who**: when `notify_on_shift`, the members checked in at that branch right now (an open
  attendance record there), through the employee bot; when `notify_managers`, the members with
  `vision.view` who see that branch, through the bot they use for owner messages. Nobody twice.
- **Cooldown**: an alert still opens every time, but its kind on that camera is announced again
  only `cooldown_s` after the last announcement.
- **Messages** (uz shown; ru and en the same), a photo with the caption when `alert_photo` and a
  photo came:
  - queue: `🟠 Navbat · Kassa 1 (Asosiy)` / `3 mijoz kutmoqda, eng uzog‘i 2 daq 10 s.` /
    `Kassada: 1 farmatsevt` with the button `🙋 Men boraman`.
  - unattended: `🔴 Kassada hech kim yo‘q · Kassa 1 (Asosiy)` / `2 mijoz 1 daq 40 s dan beri
    kutmoqda.` with `🙋 Men boraman`.
  - The button acknowledges: every copy gets the line `🙋 Alimardon boryapti · 16:42`, and the
    button goes away.
  - On `end` every copy is edited to `✅ Navbat tugadi · 3 daq 40 s davom etdi · eng ko‘p 4 kishi`
    (or `✅ Kassaga farmatsevt keldi · …`).
  - agent offline (managers only, after 5 minutes without `live/`): `⚠️ Ko‘z qutisi aloqada emas ·
    Asosiy (5 daqiqadan beri)`, and `✅ Ko‘z qutisi yana aloqada` when it returns.
- Open alerts with no news for 2 hours are resolved by a scheduled job.

## 8. Privacy

- No face recognition of customers: the detector finds person shapes only; nobody is identified.
- The staff uniform (§4) is matched by the colours of clothes only, never by face or name.
- Video stays at the pharmacy. What leaves it: live frames and live video while someone watches
  (frames kept 10 s in the cache; the video relay passes video through and stores nothing, §13), alert photos (kept `photos_keep_days`), snapshots for setup, and clips
  someone asked for (kept `clips_keep_days`).
- Masks black out areas on everything sent; with `privacy_blur`, heads are blurred on alert
  photos and on every live picture (§5.6 and §12), so a wall TV can face the customers.
- Camera and NVR passwords never leave the agent and are never logged.
- The audit log records pairing and revoking boxes, settings and zone changes, every clip request
  and the first live view of a camera per member per 10 minutes.

## 9. Demo data

`make demo` gives each demo pharmacy branch a paired box, four cameras (`Kirish` entrance,
`Kassa 1` counter mapped to a register, `Zal` floor, `Ombor` storeroom) with zones, 14 days of
minute stats during opening hours that agree with the demo sales (conversion 55–80 %, an evening
peak where the queue grows and people leave), 1–3 alerts a day, and generated illustration photos.
Demo photos are drawn scenes, never photos of real people. A demo company's live endpoint returns
moving numbers generated from the clock.

## 10. Agent command line

```
koz-agent                                              # no arguments: set up what is missing, run
koz-agent setup                                        # pairing, the NVR, start with Windows
koz-agent pair https://daybook.example KOZ-7F3K-92QD   # once, stores the token locally
koz-agent nvr set 192.168.0.250                        # asks for the NVR user and password
koz-agent sources                                      # NVR channels, RTSP sources, scenes
koz-agent run                                          # the service; status page on :8737
koz-agent run --scene rush                             # the generated scene, no cameras needed
koz-agent selftest                                     # model, speed, server reachability
koz-agent speed                                        # this PC, and the detector run chooses
koz-agent nvr record --channels 6,9 --minutes 5        # those channels to MP4 on this PC (tuning)
```

`nvr record` copies the NVR's own streams as they come (no re-encoding), at most 30 minutes, into
`~/Videos/koz-tuning/<date>` by default. It runs only when someone types it, never by itself; the
files show customers, so they stay on that PC and are deleted after the tuning.

**On Windows** the box comes as an installer, `DaybookKoz-Setup-<version>.exe`
(`edge/koz/packaging/windows`): the agent built with PyInstaller, ONNX Runtime for DirectML,
ffmpeg and the three YOLOX models, installed for one user without admin rights into
`%LOCALAPPDATA%\Programs\Daybook Ko‘z`. Its shortcut runs `koz-agent` with no arguments: a box not
paired or without cameras gets a setup in the console, in Uzbek with English in brackets (paste
the pairing command of §6.8, or the address and the code; the NVR's address, user and password
through `nvr set`; start with Windows), then it runs. Starting with Windows is a Task Scheduler
task “Daybook Koz” at the user's log on (no admin, no password stored, never stopped on battery),
which the uninstaller removes. A paired box with cameras just runs; when one already runs, its
status page opens instead.

## 11. Not in the first build

Server-side person re-identification of any kind; stored heatmaps (the day's heat layer of §12.3
lives only on the box); after-hours motion alarms; AI-written summaries (every sentence is a
template).

## 12. Same-PC live view (box-direct)

When the browser runs on the PC of the Ko‘z box (a pharmacy PC that does both, or a laptop shown
on site), the live view takes its pictures straight from the box instead of through Daybook:
8–15 pictures a second per camera instead of 1–4, every camera of the wall at once, and the
pictures never leave the PC. Everything else (numbers, alerts, setup) still goes through Daybook.
Relay frames (§5.6, §6.3) stay the fallback, and the only path for a browser elsewhere.

### 12.1 `GET http://127.0.0.1:8737/local/hello`

```json
{"version": "0.2.0", "agent": {"id": 4, "name": "Asosiy qutisi", "branch": {"id": 1, "name": "Asosiy"}},
 "server": "http://127.0.0.1:28000", "detector": "yolox-s", "device": "cuda", "max_fps": 12,
 "cameras": [{"key": "nvr:3", "name": "Kassa 1", "online": true, "enabled": true,
              "w": 640, "h": 360, "fps": 8.1}]}
```

- `agent` is null until the box is paired; `fps` is the camera's analysed frames per second.
- **Who may read it**: the status server answers only on loopback (`Host` 127.0.0.1, localhost or
  [::1], as today). A request with an `Origin` header is answered only when the origin is the
  paired Daybook's origin, or `http://127.0.0.1:<any port>` or `http://localhost:<any port>`;
  those get `Access-Control-Allow-Origin: <origin>` and `Vary: Origin`, and any other origin
  gets 403 with no data. `OPTIONS` preflights get `Access-Control-Allow-Methods: GET`,
  `Access-Control-Allow-Private-Network: true` and 204. A request without `Origin` (curl, the
  status page itself) is answered.
- **The dashboard** asks once when the live page opens (1 s timeout) and again every 30 s while it
  has no answer, but only when the dashboard itself is served from a loopback or private address,
  or `localStorage["koz.direct"] === "1"` (so a production page never triggers the browser's
  local-network prompt). It uses the box only for cameras whose `agent_id` equals `agent.id`.
- **The audit log** still hears of these views: when a camera's pictures start arriving from the
  box, the dashboard calls `POST /api/v1/owner/companies/<id>/vision/cameras/<id>/viewed/`
  (`vision.video`, 204), which logs the first look per member and camera in 10 minutes as `frame/`
  does (§8), with `direct: true`, without marking the camera watched.

### 12.2 `GET http://127.0.0.1:8737/local/stream?keys=nvr:1,nvr:3&fps=8&width=640`

- `keys`: up to 32 camera keys, comma-separated; unknown keys are ignored. `fps`: 1–15 per camera
  (default 8). `width`: 320–1280 (default 640), never upscaled. CORS as in 12.1.
- 200 `application/octet-stream`, `Cache-Control: no-store`, `Connection: close`; the body runs
  until the browser closes it. It is a sequence of messages, each: `uint32` big-endian length,
  the meta (UTF-8 JSON), `uint32` big-endian length, the JPEG (0 bytes for a ping).
- A frame's meta (§5.6 plus `seq`, `analysed`, `fps`, `age_s`, `score` and the counters):

```json
{"key": "nvr:3", "seq": 1042, "at": "2026-11-30T09:12:01.250Z", "w": 640, "h": 360,
 "analysed": true, "fps": 8.1, "queue": 2, "staff": 1, "entered_today": 41, "exited_today": 37,
 "people": [{"track": 17, "box": [0.31, 0.22, 0.12, 0.55], "role": "customer", "zone": "q1",
             "wait_s": 45, "age_s": 61, "score": 0.87}]}
```

  - The JPEG is the very frame the boxes were found on (so they match exactly), masked, heads
    blurred when `privacy_blur`, never annotated (the dashboard draws).
  - `age_s`: whole seconds since the person's track began on this camera (it ends when they leave
    the picture; nothing is kept). `analysed: false`: the camera is not enabled (or not analysed
    yet), `people` is empty and the picture is its latest one.
  - A camera is sent only when it has a new frame, at most `fps` a second; streams with the same
    `width` share one JPEG per frame.
- `predict=1` (optional): between two analyses the box also sends the camera's newer pictures,
  with every box moved along its track's velocity, marked `"predicted": true` in the meta. A slow
  analysis (24 cameras on a modest GPU: under 2 a second each) still plays at the stream's `fps`.
  The dashboard asks the wall for `fps=6&width=480&predict=1` and the focus for
  `fps=12&width=960&predict=1`.
- With no frame for 2 s the box sends a ping: meta `{"ping": true, "at": "…"}` and an empty JPEG.
- **Faster analysis while watched**: while any stream asks for a camera, the box analyses it at the
  stream's `fps` (capped by its `max_fps` and by its total budget, cameras taking turns), even
  above `analysis_fps`. Minute stats (§5.7) stay per-frame averages, so they are unaffected.

### 12.3 `GET http://127.0.0.1:8737/local/heatmap?key=nvr:3`

```json
{"key": "nvr:3", "since": "2026-11-30T00:00:00+05:00", "gw": 48, "gh": 27, "max": 913, "cells": [0, 0, 3, …]}
```

Where people stood today: the foot points of every analysed frame counted on a `gw` × `gh` grid
(row by row from the top-left), since local midnight. It lives only in the box's memory (a restart
starts it again) and never goes to Daybook. The dashboard draws it as a soft heat layer under the
boxes and refreshes it every 10 s.

### 12.4 The box on a strong PC

- `koz-agent run --device auto|cpu|cuda|dml --model auto|tiny|s|max`: `auto` (the default) tries
  an NVIDIA GPU through ONNX Runtime's CUDA provider, then any DirectX 12 GPU through DirectML
  (Windows: Intel, AMD or NVIDIA), then the CPU, among the providers its ONNX Runtime build has,
  and keeps the first on which a test picture works. The CUDA build lives in its own environment
  (`edge/koz/koz-gpu`, `.venv-gpu`), the DirectML one in the `dml` group and the Windows installer
  (§10), so the CPU install stays as it was. With DirectML on a PC with two adapters (an
  integrated GPU and a discrete one) both are measured and the faster kept. A GPU that runs
  YOLOX-tiny under 6 a second is no better than the CPU, which is then used. A GPU that fails
  while running hands its detector to the CPU for the rest of the run, at most 6 pictures a second
  each.
- **The model for this PC (`--model auto`).** On a GPU the box loads YOLOX-tiny, YOLOX-s and
  YOLOX-m (the same Apache-2.0 release, each pinned by its SHA-256; m only when its file can be
  had) and measures each. Its cameras (every source it has) at 2 analyses a second each need
  `max(6, cameras × 2)` analyses a second. The main model is the most accurate of m, s and tiny
  that keeps up with that at 80 % of its measured rate, else YOLOX-tiny; the counter cameras get
  the next more accurate loaded model that runs at least 6 a second. So an RTX 3050 at full clocks
  (tiny 176, s 65, m 34 a second) with 25 cameras runs YOLOX-s, and YOLOX-m at the counters; an
  integrated GPU (tiny 40, s 12, m 6) with 25 cameras runs YOLOX-tiny, and YOLOX-s at the counters;
  the same with 4 cameras runs YOLOX-s, and YOLOX-m at the counters. On the CPU it is YOLOX-tiny.
  YOLOX-s finds smaller and half-hidden people, YOLOX-m more still (COCO AP 32.8, 40.5 and 46.9).
- The total budget (`--budget`, inferences a second for all cameras) is measured when `run`
  starts (80 % of the main model's measured rate on the GPU; 6 on the CPU), and `--max-fps` (the
  cap of 12.2) is 12 on the GPU and 4 on the CPU. Under a short budget each camera gets a share in
  proportion to its rate.
- **The counter cameras.** The model for the counters stays loaded beside the main one for up to
  3 cameras: the `counter` ones first, then any with a queue zone (by key). In the crowd at a
  pharmacy's counter YOLOX-s found about a third more people than YOLOX-tiny (8 of about 11
  against 5, on stills). Those cameras are analysed at most 2.5 times a second, and each of their
  analyses counts in the budget at the measured cost (the main model's rate over theirs: about
  2.6–3.8 for tiny and s, about 1.9 for s and m). The status page marks them (`precise`), and
  `precise_detector` names the model.
- **`--model max`.** For a laptop on its charger: YOLOX-s on every camera and YOLOX-m on the same
  counter cameras, whatever the cameras need; when YOLOX-m is missing or under 6 a second the
  counters keep YOLOX-s. On the CPU `max` is YOLOX-tiny. The laptop launcher chooses `max` on the
  charger (`KOZ_MODEL`, docs/KOZ-LAPTOP.md). `--model tiny` and `--model s` run that model alone.
- **What the box knows of its PC.** `koz-agent speed` prints the CPU with its cores and threads,
  the RAM, the graphics adapters, the engine chosen (CUDA, DirectML or the CPU), the measured
  rates, the models and the analyses a second for all cameras, and the choice for 4 to 32 cameras.
  `run` writes the same at the start of its log, and `/api/status` carries it as `hardware`:
  `{"cpu", "cores", "threads", "ram_gb", "gpus", "os", "engine": "cuda" | "dml" | "cpu" | null,
  "adapter", "measured", "model", "precise", "cameras", "need", "budget"}` (`engine` null: the
  generated scene, no detector). §12.1's `device` is `dml` on DirectML.

### 12.5 People in a crowd

The analysis runs at 1–3 frames a second per camera, and in a queue people hide behind each other,
so a person is followed through gaps instead of being started again (a new track restarts their
age and their wait):

- **Faint detections.** The detector keeps boxes from score 0.15. Only those from 0.35 start a
  track; a fainter one (someone half hidden) continues a track seen in the last 2.5 s that has no
  match yet, if it overlaps its predicted box by IoU 0.4 or more, for at most 8 s after the
  track's last confident box (ByteTrack's second association).
- **Lost for a while.** A track not seen is kept 6 s, or 20 s when it was last in a queue zone.
  A confident box that comes back near where it went (1.2 box heights plus 0.4 a second, at most
  3.2) takes it back when the clothes' colours agree (a hue × saturation histogram of the upper and
  the lower body, similarity 0.6 or more). Without the picture only position is left, and only
  for 2.5 s, so a new customer stepping into someone's place never takes their wait.
- **Hidden legs.** A box that loses its lower part (shorter than 72 % of the person's usual
  height, its top in place) keeps the usual height for the foot point, so the person stays in
  their zone. Time hidden where they stood counts as in the queue; the 8 s grace applies only to
  time seen outside the queue zone.
- **Still counted.** Someone in a queue or staff zone not seen for up to 2.5 s still counts in
  `queue`, `staff` and `wait_s` (not in `people`, and not drawn).

## 13. Live video through Daybook

Opening a camera in the live view from anywhere plays real video: about 15 frames a second, under a
second behind, instead of relay pictures twice a second (§6.3). The box encodes the camera's frames
itself, masked and with heads blurred under `privacy_blur` like every picture it sends (§8), to
H.264, and publishes them over SRT (UDP, AES-encrypted with a passphrase) to Daybook's video relay
(MediaMTX on Daybook's server); the browser plays them over WebRTC. The relay only passes video
through while someone watches and stores nothing. Without the relay configured, with an older box,
or while the video can't connect, the live view shows the relay pictures as before. A pharmacy
needs about 0.5–1 Mbit/s of upload per camera watched as video.

### 13.1 Server settings (environment)

| Setting | |
|---|---|
| `KOZ_VIDEO_SRT` | Where boxes publish, e.g. `srt://203.0.113.5:8890`. Empty: no video (the default). |
| `KOZ_VIDEO_WHEP` | Where browsers play from, a base URL: `/koz-video/` (the same site, through Caddy) or `http://127.0.0.1:8889/` (a laptop). |
| `KOZ_VIDEO_PASSPHRASE` | The SRT passphrase (10–79 characters), the relay's `srtPublishPassphrase` too. |
| `KOZ_VIDEO_AUTH_SECRET` | The relay's auth calls carry it (§13.5). |

### 13.2 Paths and tokens

One relay path per camera: `koz/<camera id>`. Tokens are signed by Daybook (Django signing, its
`SECRET_KEY`): a publish token names the camera and its box and is good for 10 minutes, a read
token names the camera and the member and is good for 60 s. The relay checks a token once, when a
connection starts; a connection keeps going after its token expires.

### 13.3 The box

For each camera in `live/`'s `video` (§5.5) the box publishes to its `url`:

```
srt://203.0.113.5:8890?streamid=publish:koz/11:box:<token>&passphrase=…&pbkeylen=32&latency=400000
```

MPEG-TS with H.264 only: constrained baseline, no B-frames, a keyframe every second, 15 frames a
second (the latest frame repeated when the camera gives fewer), at most 960 px wide, masked and
blurred like the relay frames. It sends the boxes as `meta` without `image` (§5.6). It stops 8 s
after the camera leaves `video`; a publish that fails starts again after 2 s, doubling up to 30 s,
with the latest `url`. The status page shows each camera's video (`video`: `null`, or `{"fps",
"error"}`).

### 13.4 `GET cameras/<id>/video/` (`vision.video`)

```json
200 {"video": {"whep": "/koz-video/koz/11/whep", "token": "…"},
     "at": "2026-11-23T16:31:05.400Z", "w": 640, "h": 360, "people": [{…as 5.6}]}
```

Every call marks the camera as watched as video for 6 s (so the box sends it) and, as `frame/`,
puts the first view per member and camera in 10 minutes in the audit log. `video` is `null` when
there is no relay (§13.1), on a demo box, or when the camera's box doesn't report `video` (an
older box, or offline): the live view then keeps to `frame/`. `at`, `w`, `h` and `people` are the
latest boxes (from a relay frame or a video's `meta`), `null` and `[]` when none is fresh. The live
view polls it every 500 ms while it shows the video; each answer has a fresh token.

The browser plays the video with WHEP: `POST <whep>` with `Authorization: Bearer <token>`,
`Content-Type: application/sdp` and a receive-only offer whose ICE candidates are already gathered
→ 201 with the answer. A 404 means the box hasn't started sending yet (it needs a few seconds
after the first `video/`): the browser asks again every second for up to 15 s. It shows the relay
pictures (`frame/`) until the video plays, and goes back to them when the video fails or stops,
trying the video again after 5 s, then 10, 20, up to 60.

### 13.5 The relay's auth: `POST /api/v1/devices/koz/video-auth/?secret=<KOZ_VIDEO_AUTH_SECRET>`

Called by the relay for every connection, with MediaMTX's JSON (`user`, `password`, `token`,
`action`, `path`, `protocol`, `ip`, `id`, `query`). 200 allows; 401 refuses. Allowed: `publish`
over `srt` with a publish token (as the `password`) for that path, whose camera still belongs to
the same box, not revoked; `read` over `webrtc` with a read token (the `token`) for that path.
Everything else is refused.

### 13.6 The relay

`deploy/koz-video/`: MediaMTX (a pinned release) with only SRT (`:8890` UDP) and WebRTC (`:8889`
HTTP behind Caddy at `/koz-video/`, ICE on `:8189` UDP and TCP), `webrtcAdditionalHosts` set to the
server's public address, auth through §13.5. The firewall opens 8890/udp, 8189/udp and 8189/tcp.
