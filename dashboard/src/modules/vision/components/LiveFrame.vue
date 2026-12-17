<script setup lang="ts">
/**
 * One camera, live (docs/KOZ.md §6.3): the latest picture every `interval` ms while it is on
 * screen, the zones drawn softly with their names and the entrance line's arrow, and a rounded
 * box on every person in their role's colour. Between pictures the boxes glide (matched by track)
 * and the pictures cross-fade, so twice a second reads as movement; the label pills
 * ("Mijoz · 0:45", "Farmatsevt") keep ticking every second and are laid out so they never cover
 * each other (lib/labels.ts: the longest wait first and in its place, the others moved the least,
 * with a leader, shortened or left out when the queue is too tight). The box draws nothing on the
 * JPEG: everything on top is drawn here.
 *
 * When the Ko‘z box runs on this PC (docs/KOZ.md §12) the pictures come straight from it, 8–15 a
 * second, each with the boxes found on that very picture: then nothing glides or cross-fades, the
 * boxes simply sit on the people. Optional layers: trails (where each person's feet were over the
 * last seconds) and the day's heat (from the box only). On a camera with no pharmacist zone nobody
 * can be told apart, so a person reads `#17 · 1:02` (how long they have been in view).
 *
 * `video` plays the camera as real video through Daybook (docs/KOZ.md §13, lib/useCameraVideo.ts)
 * when the box on this PC doesn't stream it: "sd" on the wall's tiles, the rail and the TV's small
 * frames, "hd" in focus and on the TV's big frame (which shows the tile's sd video at once and
 * changes to hd with a cross-fade once that plays). The relay pictures show until the video plays,
 * then fade out over it and stop; when it stops, its last frame stays until the relay's next
 * picture fades in over it. A 0.4 box draws the people's boxes into the video itself: then nothing
 * but the zones is drawn over it (no boxes, pills or trails). From a 0.3 box the boxes come with
 * the hd answers and glide as they do between pictures. While a video is on its way the pictures
 * say "Video starting"; a picture that keeps its pictures says why only in its tooltip.
 */
import { CameraOff, Cctv, Lock, RefreshCw, Video as VideoIcon } from "@lucide/vue";
import { useResizeObserver } from "@vueuse/core";
import { computed, onBeforeUnmount, ref, shallowRef, useId, watch } from "vue";
import { useI18n } from "vue-i18n";

import { useBreakpoints } from "@/lib/useBreakpoints";

import { useSecondClock } from "../lib/clock";
import { useFrameWaits } from "../lib/frameWaits";
import { insideArrow, labelAnchor } from "../lib/geometry";
import { drawCanvasFrame, type CanvasPill } from "../lib/canvasFrame";
import { drawHeat } from "../lib/heat";
import { layoutPills, memoryOf, overlaps, type PillInput, type PillMemory, type Rect } from "../lib/labels";
import { NEUTRAL_COLOR, ROLE_COLOR, WAIT_COLOR, ZONE_COLOR } from "../lib/look";
import { formatClock, glideDuration, interpolate, steadyStarts, waitedBy, waitLevel, type DrawnPerson, type WaitStarts } from "../lib/tracks";
import { addToTrails, trailParts, type Trails } from "../lib/trails";
import { useBoxDirect, type Tier } from "../lib/useBoxDirect";
import { PACE } from "../lib/pace";
import { useCameraVideo } from "../lib/useCameraVideo";
import { useLiveFrames } from "../lib/useLiveFrames";
import { useVideoWall } from "../lib/videoWall";
import type { DirectPerson, FramePerson, HeatGrid, VideoQuality, Zone } from "../types";

const props = withDefaults(
  defineProps<{
    cameraId: number;
    zones?: Zone[];
    /** The camera reports in (live/): without it there is nothing to ask for. */
    online?: boolean;
    /** `vision.video`: live pictures are allowed. */
    canVideo?: boolean;
    /** Poll while true (on screen, in the wall's view). */
    active?: boolean;
    interval?: number;
    /** The queue rule, for the colour of the waits. */
    queueWaitS?: number;
    labels?: boolean;
    zonesVisible?: boolean;
    /** A small tile: thinner lines, no zone names, short states. */
    compact?: boolean;
    /** What a screen reader hears ("Kassa 1: 4 people, 3 in the queue"). */
    label?: string;
    /** Rounded corners of the picture. */
    rounded?: string;
    /** From the box on this PC: the wall's stream (8 a second) or the focus one (up to 15, wider). */
    tier?: Tier;
    /** Draw where each person's feet were over the last few seconds. */
    trails?: boolean;
    /** Draw the day's heat under the boxes (only from the box on this PC). */
    heat?: boolean;
    /** A tiny tile of a big wall: pills only for waits (just the time) and for people nobody can
     * tell apart; pharmacists keep their mint box without a word. */
    dense?: boolean;
    /** Play the camera as video through Daybook (§13): "sd" small, "hd" big; false: pictures only. */
    video?: false | VideoQuality;
    /** The small "Video" mark when it plays (not on the TV's wall, where every frame plays). */
    mark?: boolean;
  }>(),
  {
    zones: () => [],
    online: true,
    canVideo: true,
    active: true,
    interval: PACE.picture,
    queueWaitS: 120,
    labels: true,
    zonesVisible: true,
    compact: false,
    label: undefined,
    rounded: "14px",
    tier: "wall",
    trails: false,
    heat: false,
    dense: false,
    video: false,
    mark: true,
  },
);

const emit = defineEmits<{ status: [status: string] }>();

const { t } = useI18n();
const uid = useId();
const clock = useSecondClock();
const root = ref<HTMLElement | null>(null);

const hub = useBoxDirect();
/** The box on this PC streams this camera (§12): local and better, it wins over the video. */
const fromBox = computed(() => !!hub?.keys.value.has(props.cameraId));
/** The quality this picture plays as video (§13), or null. */
const quality = computed<VideoQuality | null>(() => (props.video && !fromBox.value && props.online && props.canVideo ? props.video : null));
const sdEl = ref<HTMLVideoElement | null>(null);
const hdEl = ref<HTMLVideoElement | null>(null);
const video = useCameraVideo(() => props.cameraId, {
  quality,
  active: () => props.active,
  place: () => {
    const box = root.value?.getBoundingClientRect();
    return box ? { width: box.width, height: box.height, top: box.top, left: box.left } : null;
  },
  sdElement: sdEl,
  hdElement: hdEl,
});
/** The video shows frames: `frame/` is no longer asked. */
const videoPlaying = computed(() => video.shown.value !== null);
const { starting: videoStarting, sdNeeded } = video;
/** Why this picture keeps its pictures, said only in its tooltip (nothing alarming). */
const KNOWN_DENIALS = new Set(["budget", "offline", "no_video", "limit"]);
const deniedText = computed(() => {
  const why = video.denied.value;
  return why && KNOWN_DENIALS.has(why) ? t(`vision.video.why.${why}`) : null;
});
const spoken = computed(() => [props.label, deniedText.value].filter(Boolean).join(". ") || undefined);

/** Beside a wall that plays video, a tile's pictures come slower (lib/pace.ts): each one is a JPEG
 * the pharmacy's uplink sends. A wall without any video keeps the given pace. */
const wall = useVideoWall();
const { isPhone } = useBreakpoints();
const pictureEvery = computed(() => {
  if (props.video !== "sd" || !wall?.hasVideo.value) return props.interval;
  return Math.max(props.interval, isPhone.value ? PACE.pictureBesideVideoPhone : PACE.pictureBesideVideo);
});

const poll = useLiveFrames(
  () => props.cameraId,
  { interval: pictureEvery, enabled: () => props.active && props.online && props.canVideo && !videoPlaying.value, tier: () => props.tier },
);
watch(poll.status, (status) => emit("status", status), { immediate: true });

const VW = 1000;
const aspect = ref(16 / 9);
const VH = computed(() => Math.round((VW / aspect.value) * 10) / 10);

// Two pictures for the cross-fade: the one fading in on top of the last.
const front = ref<string | null>(null);
const back = ref<string | null>(null);
/** A picture is up (an <img>, or the canvas of a small tile from the box). */
const shown = ref(false);
/**
 * A small tile fed by the box (the wall of 24 at 8 a second) is drawn on one canvas: picture,
 * zones, trails, boxes and pills in one pass, with nothing for the page to lay out per frame.
 */
const canvasMode = computed(() => props.compact && poll.direct.value && typeof createImageBitmap === "function");
let picture: ImageBitmap | null = null;
function dropPicture(): void {
  picture?.close();
  picture = null;
}
const progress = ref(1);
const drawn = shallowRef<DrawnPerson[]>([]);
/** When each customer's queue wait began, by track: steady across frames (lib/tracks.ts). */
const starts = shallowRef<WaitStarts>(new Map());
/** When the frame those were last read from arrived. */
const startsAt = ref(0);
let from: readonly FramePerson[] = [];
let to: readonly FramePerson[] = [];
let frame = 0;
let started = 0;
let duration = 420;

function animate(now: number): void {
  const t = Math.min(1, (now - started) / duration);
  progress.value = t;
  drawn.value = interpolate(from, to, t);
  if (t < 1) frame = requestAnimationFrame(animate);
  else back.value = null;
}

/** Nothing to show: the picture, the people and what is remembered of them go. */
function clearPicture(): void {
  front.value = back.value = null;
  shown.value = false;
  dropPicture();
  drawn.value = [];
  starts.value = new Map();
  trails.value = new Map();
  ages.clear();
  from = to = [];
  queueDraw();
}

/**
 * The people of a new picture, or of the video's meta: their waits and ages kept steady, the
 * trails, and the boxes gliding from where they were (unless `glide` is false or motion is reduced).
 */
function showPeople(people: readonly DirectPerson[], at: number, interval: number | null, glide: boolean): void {
  starts.value = steadyStarts(
    starts.value,
    people.filter((person) => person.role === "customer").map((person) => ({ key: person.track, wait: person.wait_s })),
    at,
  );
  startsAt.value = at;
  noteAges(people, at);
  if (props.trails) trails.value = addToTrails(trails.value, people, performance.now());
  cancelAnimationFrame(frame);
  from = drawn.value.filter((person) => person.state !== "left");
  to = people;
  duration = glideDuration(interval);
  const reduced = typeof document !== "undefined" && document.documentElement.dataset.motion === "reduced";
  if (!glide || reduced || typeof requestAnimationFrame !== "function") {
    progress.value = 1;
    back.value = null;
    drawn.value = interpolate(from, to, 1);
    queueDraw();
    return;
  }
  started = performance.now();
  frame = requestAnimationFrame(animate);
}

watch(
  () => poll.frame.value,
  async (next) => {
    // While the video plays the pictures are off; one still on its way waits its turn.
    if (videoPlaying.value) return;
    if (!next) {
      // The video's last frame stays until the relay's next picture (or the hold ends).
      if (!videoOn.value) clearPicture();
      return;
    }
    let url: string | null = null;
    if (canvasMode.value && next.blob) {
      // Decoded off the main thread, straight to the tile's size.
      let bitmap: ImageBitmap | null = null;
      try {
        const dpr = Math.min(2, window.devicePixelRatio || 1);
        const { w: cw, h: ch } = size.value;
        bitmap = await createImageBitmap(
          next.blob,
          cw > 0 && ch > 0 ? { resizeWidth: Math.max(1, Math.round(cw * dpr)), resizeHeight: Math.max(1, Math.round(ch * dpr)), resizeQuality: "medium" } : undefined,
        );
      } catch {
        bitmap = null;
      }
      if (poll.frame.value !== next || !canvasMode.value) {
        bitmap?.close();
        return;
      }
      if (bitmap) {
        dropPicture();
        picture = bitmap;
      }
      front.value = back.value = null;
    } else {
      url = next.src;
      // Decode first, so the swap never shows a blank or half-drawn picture.
      try {
        const image = new Image();
        image.src = url;
        await image.decode();
      } catch {
        // A picture the browser can't decode still goes up: its alt text is honest.
      }
      if (poll.frame.value !== next) return;
      dropPicture();
    }
    if (videoPlaying.value) return;
    // Back from the video: this picture fades in over its last frame (the pictures' enter).
    const fromVideo = videoOn.value;
    if (fromVideo) {
      clearTimeout(holdTimer);
      videoOn.value = false;
      drawnIn.value = false;
    }
    if (next.w > 0 && next.h > 0) aspect.value = next.w / next.h;
    // From the box the boxes belong to this very picture: no glide and no cross-fade.
    const exact = poll.direct.value;
    if (url !== null) {
      back.value = exact || fromVideo ? null : front.value;
      front.value = url;
    }
    shown.value = true;
    if (import.meta.env.DEV && typeof window !== "undefined") {
      const counter = window as unknown as { __kozShown?: number };
      counter.__kozShown = (counter.__kozShown ?? 0) + 1;
    }
    showPeople(next.people, poll.receivedAt.value, poll.interval.value, !exact && (!!back.value || fromVideo));
  },
);
watch(canvasMode, (on) => {
  if (!on) dropPicture();
});

// ─── The video (docs/KOZ.md §13) ───────────────────────────────────────────

/** How long the video's last frame stays when it stops, waiting for the relay's next picture
 * (as long as the relay keeps its own last picture). */
const HOLD_MS = 4_000;
/** The <video> is the picture: it plays, or holds its last frame until the relay's next picture. */
const videoOn = ref(false);
let holdTimer: ReturnType<typeof setTimeout> | undefined;

/** The video on screen has the people's boxes in its frames (a 0.4 box): only the zones go over
 * it. Kept while its last frame holds, so no boxes of ours land on the ones drawn in. */
const drawnIn = ref(false);
watch(
  () => [video.shown.value, video.boxesDrawn.value] as const,
  ([playing, boxes]) => {
    if (!playing) return;
    drawnIn.value = boxes;
    if (boxes) forgetPeople();
  },
);

watch(videoPlaying, (playing) => {
  clearTimeout(holdTimer);
  if (playing) {
    if (!videoOn.value) {
      // The relay pictures fade out over the video (their leave) and stop coming.
      cancelAnimationFrame(frame);
      front.value = back.value = null;
      progress.value = 1;
      videoOn.value = true;
    }
    shown.value = true;
    sizeFromVideo();
    const meta = video.meta.value;
    if (drawnIn.value) forgetPeople();
    else if (meta) showPeople(meta.people, video.receivedAt.value, video.interval.value, true);
    return;
  }
  if (videoOn.value) holdTimer = setTimeout(endHold, HOLD_MS);
});
// A 0.3 box's boxes over its video, from the answers' meta, gliding as between pictures.
watch(video.meta, (meta) => {
  if (meta && videoPlaying.value && !drawnIn.value) showPeople(meta.people, video.receivedAt.value, video.interval.value, true);
});

/** The video draws the people itself: ours go, with what is remembered of them. */
function forgetPeople(): void {
  cancelAnimationFrame(frame);
  drawn.value = [];
  from = to = [];
  starts.value = new Map();
  trails.value = new Map();
  ages.clear();
  queueDraw();
}

/** No relay picture came in time: nothing is shown rather than a frozen video. */
function endHold(): void {
  if (!videoOn.value || videoPlaying.value) return;
  videoOn.value = false;
  drawnIn.value = false;
  clearPicture();
}

/** The frame takes the video's own shape. */
function sizeFromVideo(): void {
  const el = video.shown.value === "sd" ? sdEl.value : video.shown.value === "hd" ? hdEl.value : null;
  if (videoOn.value && el && el.videoWidth > 0 && el.videoHeight > 0) aspect.value = el.videoWidth / el.videoHeight;
}

/** A picture is up for the layers over it: a relay or box picture as an <img>, or the video. */
const overlay = computed(() => !!front.value || videoOn.value);

onBeforeUnmount(() => {
  cancelAnimationFrame(frame);
  cancelAnimationFrame(drawQueued);
  clearTimeout(holdTimer);
  dropPicture();
});

/**
 * When each person came into view, by track (`Date.now()` time): from the box's `age_s`, else
 * when this page first saw them. Kept steady like the waits; forgotten 5 s after they leave.
 */
const ages = new Map<number, { start: number; seen: number }>();
function noteAges(people: readonly DirectPerson[], at: number): void {
  for (const person of people) {
    const estimate = typeof person.age_s === "number" ? at - person.age_s * 1000 : null;
    const before = ages.get(person.track);
    let start = estimate ?? before?.start ?? at;
    if (before && estimate !== null && Math.abs(before.start - estimate) <= 1500) start = Math.min(before.start, estimate);
    ages.set(person.track, { start, seen: at });
  }
  for (const [track, entry] of ages) if (at - entry.seen > 5000) ages.delete(track);
}

/** Where each person's feet were (normalized), for the trails layer. */
const trails = shallowRef<Trails>(new Map());
watch(
  () => props.trails,
  (on) => {
    if (!on) trails.value = new Map();
  },
);

// ─── The day's heat, from the box on this PC (docs/KOZ.md §12.3) ───────────

const heatGrid = shallowRef<HeatGrid | null>(null);
const heatCanvas = ref<HTMLCanvasElement | null>(null);
let heatTimer: ReturnType<typeof setInterval> | undefined;
watch(
  [() => props.heat && props.active, poll.key, poll.direct],
  ([on, key, direct]) => {
    clearInterval(heatTimer);
    heatGrid.value = null;
    if (!on || !key || !direct || !hub) return;
    const load = async () => {
      const grid = await hub.heat(key);
      if (props.heat && poll.key.value === key) heatGrid.value = grid;
    };
    void load();
    heatTimer = setInterval(load, 10_000);
  },
  { immediate: true },
);
onBeforeUnmount(() => clearInterval(heatTimer));

// The page's numbers read this camera's longest wait from these frames (or the video's meta) while
// they arrive (lib/frameWaits.ts): the same second as its pill.
const frameWaits = useFrameWaits();
const longestStart = computed<number | null | undefined>(() => {
  // A video with the boxes drawn in carries no waits: the page reads the live report.
  if (!shown.value || drawnIn.value || !(videoOn.value ? video.feedActive.value : poll.active.value)) return undefined;
  let first: number | null = null;
  for (const entry of starts.value.values()) if (entry.seen === startsAt.value && (first === null || entry.start < first)) first = entry.start;
  return first;
});
if (frameWaits) {
  watch(
    [longestStart, () => props.cameraId],
    ([start, id], previous) => {
      const before = previous?.[1];
      if (before !== undefined && before !== id) frameWaits.delete(before);
      if (start === undefined) frameWaits.delete(id);
      else frameWaits.set(id, start);
    },
    { immediate: true },
  );
  onBeforeUnmount(() => frameWaits.delete(props.cameraId));
}

/** Without a pharmacist zone nobody can be told apart: people read as a number and a time. */
const neutral = computed(() => !props.zones.some((zone) => zone.kind === "staff"));

const people = computed(() =>
  drawn.value.map((person) => {
    const [x, y, w, h] = person.box;
    const wait = person.role === "customer" ? waitedBy(starts.value.get(person.track)?.start, clock.value) : null;
    const level = waitLevel(wait, props.queueWaitS);
    const plain = neutral.value && person.role !== "staff" && wait === null;
    return {
      key: person.track,
      x,
      y,
      w,
      h,
      wait,
      plain,
      age: plain ? waitedBy(ages.get(person.track)?.start, clock.value) : null,
      opacity: person.opacity,
      color: plain ? NEUTRAL_COLOR : ROLE_COLOR[person.role],
      waitColor: wait !== null ? WAIT_COLOR[level] : null,
      staff: person.role === "staff",
    };
  }),
);

/** The trails, fading with age, in the colour of the person's box (normalized points). */
const trailData = computed(() => {
  if (!props.trails || !shown.value || drawnIn.value) return [];
  const now = performance.now();
  const colorOf = new Map<number, string>();
  for (const person of people.value) colorOf.set(person.key, person.color);
  const base = props.compact ? 2 : 3;
  const out: Array<{ key: string; points: Array<[number, number]>; color: string; opacity: number; width: number }> = [];
  for (const [track, points] of trails.value) {
    const color = colorOf.get(track);
    if (!color) continue;
    trailParts(points, now).forEach((part, index) => out.push({ key: `${track}-${index}`, points: part.points, color, opacity: part.opacity, width: base * part.width }));
  }
  return out;
});
/** The same as SVG lines. */
const trailLines = computed(() => (canvasMode.value ? [] : trailData.value.map((line) => ({ ...line, points: line.points.map(([x, y]) => `${x * VW},${y * VH.value}`).join(" ") }))));

const shapes = computed(() =>
  props.zones.map((zone) => {
    const points = zone.points.map(([x, y]) => `${x * VW},${y * VH.value}`).join(" ");
    const tag = zone.kind === "line" ? midpoint(zone) : labelAnchor(zone.points);
    let arrow: { x1: number; y1: number; x2: number; y2: number } | null = null;
    if (zone.kind === "line" && zone.points.length === 2) {
      const { from: a, to: b } = insideArrow(zone.points[0]!, zone.points[1]!, zone.in ?? "left", { w: VW, h: VH.value }, props.compact ? 34 : 46);
      arrow = { x1: a[0] * VW, y1: a[1] * VH.value, x2: b[0] * VW, y2: b[1] * VH.value };
    }
    return { zone, points, color: ZONE_COLOR[zone.kind], tag, arrow };
  }),
);

function midpoint(zone: Zone): [number, number] {
  const [a, b] = zone.points;
  if (!a || !b) return [0.5, 0.5];
  return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
}

// ─── Label pills, laid out in pixels so they never overlap ─────────────────

const size = ref({ w: 960, h: 540 });
/** The chips the slot puts on the picture (name, live mark, numbers): pills keep clear of them. */
const reserved = shallowRef<Rect[]>([]);
function measureReserved(): void {
  const el = root.value;
  if (!el) return;
  const origin = el.getBoundingClientRect();
  const nodes = [...el.querySelectorAll<HTMLElement>("[data-reserve]"), ...[...el.querySelectorAll<HTMLElement>("[data-reserve-children]")].flatMap((node) => [...node.children] as HTMLElement[])];
  const next = nodes
    .map((node) => node.getBoundingClientRect())
    .filter((box) => box.width > 0 && box.height > 0)
    .map((box) => ({ x: Math.round(box.left - origin.left - 2), y: Math.round(box.top - origin.top - 2), w: Math.round(box.width + 4), h: Math.round(box.height + 4) }));
  const same = next.length === reserved.value.length && next.every((r, i) => {
    const before = reserved.value[i]!;
    return r.x === before.x && r.y === before.y && r.w === before.w && r.h === before.h;
  });
  if (!same) reserved.value = next;
}
useResizeObserver(root, (entries) => {
  const box = entries[0]?.contentRect;
  if (box && box.width > 0 && box.height > 0) size.value = { w: box.width, h: box.height };
  measureReserved();
});
/** In canvas mode the heat is drawn into the tile's canvas, under the boxes: kept ready here. */
let heatImage: HTMLCanvasElement | null = null;
watch([heatGrid, size, canvasMode], () => {
  const grid = heatGrid.value;
  if (!grid || !canvasMode.value) {
    heatImage = null;
    return;
  }
  heatImage ??= document.createElement("canvas");
  const w = Math.max(1, Math.round(size.value.w));
  const h = Math.max(1, Math.round(size.value.h));
  if (heatImage.width !== w) heatImage.width = w;
  if (heatImage.height !== h) heatImage.height = h;
  const ctx = heatImage.getContext("2d");
  if (ctx) drawHeat(ctx, grid, w, h);
  queueDraw();
});
watch([heatGrid, size, heatCanvas], () => {
  const el = heatCanvas.value;
  const grid = heatGrid.value;
  if (!el || !grid) return;
  const w = Math.max(1, Math.round(size.value.w));
  const h = Math.max(1, Math.round(size.value.h));
  if (el.width !== w) el.width = w;
  if (el.height !== h) el.height = h;
  const ctx = el.getContext("2d");
  if (ctx) drawHeat(ctx, grid, w, h);
});
// The chips' words change with the numbers (a queue of 3, then 12): measure again now and then.
let reserveTimer: ReturnType<typeof setInterval> | undefined;
watch(
  () => shown.value,
  (up) => {
    clearInterval(reserveTimer);
    if (!up) return;
    requestAnimationFrame(measureReserved);
    reserveTimer = setInterval(measureReserved, 2000);
  },
  { immediate: true },
);
onBeforeUnmount(() => clearInterval(reserveTimer));
// The video's mark comes with the video: the pills make room for it at once.
watch([videoPlaying, videoStarting], () => {
  if (typeof requestAnimationFrame === "function") requestAnimationFrame(measureReserved);
});

const font = computed(() => (props.compact ? 10 : 11.5));
const pillHeight = computed(() => (props.compact ? 16 : 21));
/** Padding, the role dot and the space after it. */
const chrome = computed(() => (props.compact ? 12 + 6 + 5 : 16 + 6 + 6));

let measure: CanvasRenderingContext2D | null | undefined;
const measured = new Map<string, number>();
// Widths measured before Figtree arrived were the fallback font's: measure again once it has.
void (typeof document !== "undefined" ? document.fonts?.ready : undefined)?.then(() => measured.clear());
/** A text's width; digits all count as "0" (they are tabular), so a ticking wait never resizes its pill. */
function textWidth(text: string): number {
  const shape = text.replace(/[0-9]/g, "0");
  const key = `${font.value}|${shape}`;
  let width = measured.get(key);
  if (width === undefined) {
    if (measure === undefined) {
      try {
        measure = document.createElement("canvas").getContext("2d");
      } catch {
        measure = null;
      }
    }
    if (measure) {
      measure.font = `600 ${font.value}px "Figtree Variable", Figtree, system-ui, sans-serif`;
      width = measure.measureText(shape).width;
    } else width = shape.length * font.value * 0.56;
    measured.set(key, width);
  }
  return Math.ceil(width + 3);
}

/**
 * Zone name tags, in pixels: at the zone's top left (a line's middle), hanging leftwards near the
 * right edge so they stay inside the picture, and left out where a chip of the slot sits. Pills
 * keep clear of them.
 */
/** Today's entrance counts, from the box (its line zones show them). */
const lineCounts = computed(() => {
  const direct = poll.frame.value?.direct;
  return direct && direct.entered !== null && direct.exited !== null ? t("vision.line.counts", { in: direct.entered, out: direct.exited }) : null;
});

const tags = computed(() => {
  if (!props.zonesVisible || props.compact) return [];
  return shapes.value
    .filter((shape) => shape.zone.kind !== "mask")
    .map((shape) => {
      const text = shape.zone.kind === "line" && lineCounts.value ? `${t("vision.zone.line")} · ${lineCounts.value}` : t(`vision.zone.${shape.zone.kind}`);
      const w = textWidth(text) + 22;
      const ax = shape.tag[0] * size.value.w;
      const ay = shape.tag[1] * size.value.h;
      let rect: Rect = shape.zone.kind === "line" ? { x: ax - w / 2, y: ay + 10, w, h: 20 } : { x: ax + 6, y: ay + 6, w, h: 20 };
      if (rect.x + rect.w > size.value.w - 6) rect = { ...rect, x: size.value.w - 6 - rect.w };
      if (rect.x < 6) rect = { ...rect, x: 6 };
      return { key: shape.zone.id, kind: shape.zone.kind, color: shape.color, rect, text };
    })
    .filter((tag) => !reserved.value.some((chip) => overlaps(tag.rect, chip)));
});
const tagRects = computed<Rect[]>(() => tags.value.map((tag) => tag.rect));

/** `#17`: a short number for a person nobody can tell apart (the track, shortened). */
function personTag(track: number, age: number | null): string {
  const n = `#${Math.abs(track) % 1000}`;
  return age === null ? n : `${n} · ${formatClock(age)}`;
}

interface PillLook {
  full: string;
  short: string;
  color: string;
  waitColor: string | null;
  opacity: number;
  wait: number | null;
}

let memory: Map<number, PillMemory> = new Map();
const pills = computed(() => {
  if (!props.labels || !shown.value || drawnIn.value) return [];
  const { w: W, h: H } = size.value;
  const items: PillInput[] = [];
  const looks = new Map<number, PillLook>();
  for (const person of people.value) {
    // A person fading out no longer claims room.
    if (person.opacity < 0.35) continue;
    // A tiny tile says only what matters: who has been waiting how long.
    if (props.dense && (person.staff || (person.wait === null && !person.plain))) continue;
    const full = person.staff
      ? t("vision.person.staff")
      : person.wait !== null
        ? `${t("vision.person.customer")} · ${formatClock(person.wait)}`
        : person.plain
          ? personTag(person.key, person.age)
          : t("vision.person.customer");
    const short = person.wait !== null ? formatClock(person.wait) : person.plain ? personTag(person.key, null) : full;
    const shown = props.dense && person.wait !== null ? short : full;
    looks.set(person.key, { full: shown, short, color: person.color, waitColor: person.waitColor, opacity: person.opacity, wait: person.wait });
    items.push({
      key: person.key,
      box: { x: person.x * W, y: person.y * H, w: person.w * W, h: person.h * H },
      width: textWidth(shown) + chrome.value,
      shortWidth: textWidth(short) + chrome.value,
      height: pillHeight.value,
      // The longest wait first, then the other waits, then customers, then pharmacists.
      priority: person.wait !== null ? 10_000 + person.wait : person.staff ? 10 : 100,
    });
  }
  const placements = layoutPills(items, size.value, memory, { obstacles: [...reserved.value, ...tagRects.value], gap: props.compact ? 2 : 3 });
  memory = memoryOf(placements);
  const longest = Math.max(-1, ...[...looks.values()].map((look) => look.wait ?? -1));
  return placements.map((placement) => {
    const look = looks.get(placement.key)!;
    return { ...placement, ...look, text: placement.form === "full" ? look.full : look.short, longest: look.wait !== null && look.wait === longest && longest > 0 };
  });
});

// ─── The canvas of a small tile from the box ───────────────────────────────

const tileCanvas = ref<HTMLCanvasElement | null>(null);
let drawQueued = 0;
function queueDraw(): void {
  if (!canvasMode.value || drawQueued || typeof requestAnimationFrame !== "function") return;
  drawQueued = requestAnimationFrame(() => {
    drawQueued = 0;
    paint();
  });
}
function paint(): void {
  const el = tileCanvas.value;
  if (!el || !canvasMode.value) return;
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const { w, h } = size.value;
  const W = Math.max(1, Math.round(w * dpr));
  const H = Math.max(1, Math.round(h * dpr));
  if (el.width !== W) el.width = W;
  if (el.height !== H) el.height = H;
  const ctx = el.getContext("2d");
  if (!ctx) return;
  const canvasPills: CanvasPill[] = pills.value.map((pill) => ({
    x: pill.x,
    y: pill.y,
    w: pill.w,
    h: pill.h,
    text: pill.text,
    color: pill.color,
    textColor: pill.waitColor ?? "#fbf6ee",
    opacity: pill.opacity,
    ring: pill.longest ? (pill.waitColor ?? pill.color) : null,
    leader: pill.leader,
  }));
  drawCanvasFrame(ctx, {
    picture,
    heat: props.heat ? heatImage : null,
    w,
    h,
    dpr,
    zones: props.zones,
    zonesVisible: props.zonesVisible,
    trails: trailData.value,
    people: people.value.map((person) => ({ x: person.x, y: person.y, w: person.w, h: person.h, color: person.color, stroke: person.waitColor === WAIT_COLOR.over ? WAIT_COLOR.over : person.color, opacity: person.opacity })),
    pills: canvasPills,
    compact: props.compact,
    // The canvas is in device pixels: the type is too.
    font: `600 ${font.value * dpr}px "Figtree Variable", Figtree, system-ui, sans-serif`,
  });
}
watch([people, pills, trailData, size, () => props.zones, () => props.zonesVisible, tileCanvas], queueDraw);

/** The marks' corner, at the padding of the chips around them. */
const markPlace = computed(() => (props.dense ? "bottom-1.5 right-1.5 gap-1 px-1.5 py-1 text-[10px]" : props.compact ? "bottom-2.5 right-2.5 gap-1 px-2 py-1 text-[10px]" : "bottom-3.5 right-3.5 gap-1.5 px-2.5 py-1 text-[10.5px]"));

const state = computed<"offline" | "denied" | "connecting" | "waiting" | "error" | null>(() => {
  if (!props.online) return "offline";
  if (!props.canVideo || poll.status.value === "denied") return "denied";
  if (shown.value) return null;
  if (poll.status.value === "waiting") return "waiting";
  if (poll.status.value === "error") return "error";
  return "connecting";
});
</script>

<template>
  <div
    ref="root"
    class="koz-frame relative isolate overflow-hidden bg-[#0f0d0b] text-[#f6efe4]"
    :style="{ aspectRatio: aspect, borderRadius: rounded }"
    role="img"
    :aria-label="spoken"
    :title="deniedText ?? undefined"
    :data-state="state ?? 'live'"
    :data-direct="poll.direct.value || undefined"
    :data-compact="compact || undefined"
    :data-video="videoPlaying ? 'playing' : videoStarting ? 'starting' : undefined"
    :data-quality="video.shown.value ?? undefined"
    :data-denied="video.denied.value ?? undefined"
  >
    <canvas v-if="canvasMode" ref="tileCanvas" class="absolute inset-0 size-full" aria-hidden="true" data-canvas />
    <!-- The video (§13) lies under the relay pictures until it plays, then shows in their place. In
         focus the tile's sd video lies over the hd one until that plays, then fades away. -->
    <video
      v-if="quality === 'hd'"
      ref="hdEl"
      class="pointer-events-none absolute inset-0 size-full object-fill"
      muted
      autoplay
      playsinline
      disablepictureinpicture
      aria-hidden="true"
      data-live-video="hd"
      @loadedmetadata="sizeFromVideo"
      @resize="sizeFromVideo"
    />
    <Transition name="koz-swap">
      <video
        v-if="sdNeeded"
        ref="sdEl"
        class="pointer-events-none absolute inset-0 size-full object-fill"
        muted
        autoplay
        playsinline
        disablepictureinpicture
        aria-hidden="true"
        data-live-video="sd"
        @loadedmetadata="sizeFromVideo"
        @resize="sizeFromVideo"
      />
    </Transition>
    <Transition name="koz-swap">
      <div v-if="!videoOn" class="absolute inset-0" data-pictures>
        <img v-if="back" :src="back" alt="" aria-hidden="true" draggable="false" class="absolute inset-0 size-full select-none object-fill" />
        <img
          v-if="front"
          :src="front"
          alt=""
          aria-hidden="true"
          draggable="false"
          class="absolute inset-0 size-full select-none object-fill"
          :style="{ opacity: back ? progress : 1 }"
        />
      </div>
    </Transition>
    <canvas v-if="heat && heatGrid && shown && !canvasMode" ref="heatCanvas" class="koz-heat pointer-events-none absolute inset-0 size-full" aria-hidden="true" />

    <svg v-if="overlay" class="absolute inset-0 size-full" :viewBox="`0 0 ${VW} ${VH}`" preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <pattern :id="`hatch-${uid}`" width="14" height="14" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <rect width="14" height="14" fill="#090909" />
          <line x1="0" y1="0" x2="0" y2="14" stroke="rgba(255,255,255,0.09)" stroke-width="5" />
        </pattern>
        <marker :id="`arrow-${uid}`" viewBox="0 0 10 10" refX="6" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
          <path d="M 0 0 L 10 5 L 0 10 z" fill="#ffffff" />
        </marker>
      </defs>
      <g v-if="zonesVisible">
        <template v-for="shape in shapes" :key="shape.zone.id">
          <polygon
            v-if="shape.zone.kind === 'mask'"
            :points="shape.points"
            :fill="`url(#hatch-${uid})`"
            stroke="rgba(255,255,255,0.4)"
            stroke-dasharray="6 5"
            stroke-width="1.25"
            vector-effect="non-scaling-stroke"
          />
          <template v-else-if="shape.zone.kind === 'line'">
            <polyline :points="shape.points" fill="none" stroke="rgba(0,0,0,0.45)" stroke-width="5" stroke-linecap="round" vector-effect="non-scaling-stroke" />
            <polyline :points="shape.points" fill="none" stroke="#ffffff" stroke-width="2.25" stroke-dasharray="10 7" stroke-linecap="round" vector-effect="non-scaling-stroke" />
            <line
              v-if="shape.arrow"
              :x1="shape.arrow.x1"
              :y1="shape.arrow.y1"
              :x2="shape.arrow.x2"
              :y2="shape.arrow.y2"
              stroke="#ffffff"
              stroke-width="2.5"
              stroke-linecap="round"
              vector-effect="non-scaling-stroke"
              :marker-end="`url(#arrow-${uid})`"
            />
          </template>
          <polygon
            v-else
            :points="shape.points"
            :fill="shape.color"
            fill-opacity="0.1"
            :stroke="shape.color"
            stroke-opacity="0.8"
            stroke-dasharray="7 6"
            stroke-width="1.5"
            vector-effect="non-scaling-stroke"
          />
        </template>
      </g>
      <g v-if="trailLines.length" class="koz-trails" fill="none" stroke-linecap="round" stroke-linejoin="round">
        <polyline
          v-for="line in trailLines"
          :key="line.key"
          :points="line.points"
          :stroke="line.color"
          :stroke-opacity="line.opacity"
          :stroke-width="line.width"
          vector-effect="non-scaling-stroke"
        />
      </g>
      <g>
        <g v-for="person in people" :key="person.key" :opacity="person.opacity">
          <rect
            :x="person.x * VW"
            :y="person.y * VH"
            :width="person.w * VW"
            :height="person.h * VH"
            :rx="Math.min(compact ? 8 : 12, person.w * VW * 0.14)"
            fill="none"
            stroke="rgba(0,0,0,0.38)"
            :stroke-width="compact ? 3.5 : 5"
            vector-effect="non-scaling-stroke"
          />
          <rect
            :x="person.x * VW"
            :y="person.y * VH"
            :width="person.w * VW"
            :height="person.h * VH"
            :rx="Math.min(compact ? 8 : 12, person.w * VW * 0.14)"
            :fill="person.color"
            fill-opacity="0.08"
            :stroke="person.waitColor === WAIT_COLOR.over ? WAIT_COLOR.over : person.color"
            :stroke-width="compact ? 1.5 : 2.25"
            vector-effect="non-scaling-stroke"
          />
        </g>
      </g>
    </svg>

    <!-- Zone names: HTML, so they stay crisp at any size. -->
    <div v-if="overlay && tags.length" class="pointer-events-none absolute inset-0" aria-hidden="true">
      <span
        v-for="tag in tags"
        :key="tag.key"
        class="koz-tag absolute inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 text-[11px] font-semibold"
        :style="{ left: `${tag.rect.x}px`, top: `${tag.rect.y}px`, height: `${tag.rect.h}px`, '--tag': tag.color }"
        :data-line="tag.kind === 'line' || undefined"
      >
        <span class="size-1.5 rounded-full" :style="{ background: tag.color }" />{{ tag.text }}
      </span>
    </div>

    <!-- The label pills, never on each other, with a leader when moved away from their box. -->
    <div v-if="overlay && labels" class="pointer-events-none absolute inset-0" aria-hidden="true">
      <svg class="absolute inset-0 size-full" :viewBox="`0 0 ${size.w} ${size.h}`" preserveAspectRatio="none">
        <template v-for="pill in pills" :key="`leader-${pill.key}`">
          <g v-if="pill.leader" :opacity="pill.opacity" data-leader>
            <line :x1="pill.leader.x1" :y1="pill.leader.y1" :x2="pill.leader.x2" :y2="pill.leader.y2" stroke="rgba(10,8,6,0.6)" stroke-width="3.5" stroke-linecap="round" />
            <line :x1="pill.leader.x1" :y1="pill.leader.y1" :x2="pill.leader.x2" :y2="pill.leader.y2" stroke="rgba(255,255,255,0.92)" stroke-width="1.5" stroke-linecap="round" />
            <circle :cx="pill.leader.x2" :cy="pill.leader.y2" r="3.25" :fill="pill.waitColor ?? pill.color" stroke="rgba(10,8,6,0.7)" stroke-width="1.5" />
          </g>
        </template>
      </svg>
      <span
        v-for="pill in pills"
        :key="pill.key"
        :class="['koz-pill absolute inline-flex items-center justify-center gap-1.5 overflow-hidden whitespace-nowrap rounded-full font-semibold tabular-nums', compact ? 'text-[10px]' : 'text-[11.5px]']"
        :style="{ left: `${pill.x}px`, top: `${pill.y}px`, width: `${pill.w}px`, height: `${pill.h}px`, opacity: pill.opacity, '--ring': pill.waitColor ?? pill.color }"
        :data-longest="pill.longest || undefined"
        :data-form="pill.form"
      >
        <span class="size-1.5 shrink-0 rounded-full" :style="{ background: pill.color }" />
        <span :style="pill.waitColor ? { color: pill.waitColor } : undefined">{{ pill.text }}</span>
      </span>
    </div>

    <!-- The one mark that this is real video, out of the pills' way; or that it is on its way. -->
    <Transition name="koz-swap" mode="out-in">
      <span
        v-if="labels && mark && videoPlaying"
        key="video"
        :class="['koz-chip pointer-events-none absolute inline-flex items-center rounded-full font-bold uppercase tracking-[0.06em] text-white/80', markPlace]"
        aria-hidden="true"
        data-reserve
        data-video-mark
      >
        <VideoIcon :size="dense ? 11 : 12" class="shrink-0 text-white/65" /><template v-if="!dense">{{ t("vision.live.video") }}</template>
      </span>
      <span
        v-else-if="labels && videoStarting"
        key="starting"
        :class="['koz-chip pointer-events-none absolute inline-flex items-center rounded-full font-semibold text-white/85', markPlace]"
        :title="dense ? t('vision.live.videoStarting') : undefined"
        role="status"
        data-reserve
        data-video-starting
      >
        <span class="koz-dots" aria-hidden="true"><i /><i /><i /></span><template v-if="!dense">{{ t("vision.live.videoStarting") }}</template>
      </span>
    </Transition>

    <!-- What stands in for the picture: never a spinner on black without words. A small tile of the
         wall on one screen (about 100 px high) has room for the words alone, between its name at
         the top and its numbers at the bottom: with the icon they ran under the numbers. -->
    <div v-if="state" :class="['koz-state absolute inset-0 grid place-items-center text-center', dense ? 'px-2 py-1' : 'p-3']" :data-kind="state">
      <div class="flex max-w-[22rem] flex-col items-center gap-2">
        <span v-if="!dense" :class="['grid place-items-center rounded-full bg-white/8 text-white/80', compact ? 'size-8' : 'size-11']" data-state-icon>
          <CameraOff v-if="state === 'offline'" :size="compact ? 16 : 20" />
          <Lock v-else-if="state === 'denied'" :size="compact ? 16 : 20" />
          <RefreshCw v-else-if="state === 'error'" :size="compact ? 16 : 20" />
          <Cctv v-else :size="compact ? 16 : 20" class="koz-breathe" />
        </span>
        <p :class="['font-medium text-white/85', dense ? 'text-[11px] leading-snug' : compact ? 'text-xs' : 'text-sm']">{{ t(`vision.camera.${state}`) }}</p>
      </div>
    </div>

    <slot />
  </div>
</template>

<style scoped>
.koz-frame {
  box-shadow: inset 0 0 0 1px rgb(255 255 255 / 0.04);
}
/* Many small pictures at 8 a second: no glass blur under the pills (it costs the GPU every frame). */
.koz-frame[data-compact] .koz-pill {
  -webkit-backdrop-filter: none;
  backdrop-filter: none;
  background: rgb(16 13 10 / 0.8);
}
/* Plain alpha: "screen" washed the colours out on bright pharmacies. */
.koz-heat {
  opacity: 0.8;
}
.koz-trails {
  filter: drop-shadow(0 0 1.5px rgb(0 0 0 / 0.55));
}
.koz-pill,
.koz-tag {
  background: rgb(16 13 10 / 0.72);
  color: #fbf6ee;
  -webkit-backdrop-filter: blur(6px);
  backdrop-filter: blur(6px);
  box-shadow: 0 1px 2px rgb(0 0 0 / 0.35);
  will-change: left, top;
}
/* The longest wait reads first: a thin ring in its colour. */
.koz-pill[data-longest] {
  background: rgb(16 13 10 / 0.86);
  box-shadow:
    0 0 0 1.5px var(--ring),
    0 2px 8px rgb(0 0 0 / 0.45);
}
.koz-tag {
  background: rgb(16 13 10 / 0.55);
  color: color-mix(in srgb, var(--tag) 70%, #ffffff);
}
.koz-tag[data-line] {
  color: #ffffff;
}
/* The live video's mark: the same glass as the tile's chips. */
.koz-chip {
  background: rgb(14 11 9 / 0.58);
  -webkit-backdrop-filter: blur(8px);
  backdrop-filter: blur(8px);
  box-shadow: inset 0 0 0 1px rgb(255 255 255 / 0.06);
}
/* "Video starting": three dots breathing one after another. */
.koz-dots {
  display: inline-flex;
  gap: 2px;
}
.koz-dots i {
  width: 3.5px;
  height: 3.5px;
  border-radius: 999px;
  background: currentColor;
  animation: koz-dot 1.1s ease-in-out infinite;
}
.koz-dots i:nth-child(2) {
  animation-delay: 0.15s;
}
.koz-dots i:nth-child(3) {
  animation-delay: 0.3s;
}
@keyframes koz-dot {
  0%,
  80%,
  100% {
    opacity: 0.3;
    transform: translateY(0);
  }
  40% {
    opacity: 1;
    transform: translateY(-1.5px);
  }
}
/* The relay pictures and the video hand over with a short fade, never a blank frame. */
.koz-swap-enter-active,
.koz-swap-leave-active {
  transition: opacity 0.3s ease;
}
.koz-swap-enter-from,
.koz-swap-leave-to {
  opacity: 0;
}
.koz-state {
  background:
    radial-gradient(120% 90% at 50% 40%, rgb(255 255 255 / 0.05), transparent 60%),
    linear-gradient(180deg, #1a1714, #0f0d0b);
}
.koz-state[data-kind="connecting"]::after,
.koz-state[data-kind="waiting"]::after {
  content: "";
  position: absolute;
  inset: 0;
  background: linear-gradient(100deg, transparent 30%, rgb(255 255 255 / 0.05) 50%, transparent 70%);
  background-size: 220% 100%;
  animation: koz-shine 1.8s linear infinite;
}
@keyframes koz-shine {
  from {
    background-position: 120% 0;
  }
  to {
    background-position: -120% 0;
  }
}
.koz-breathe {
  animation: koz-breathe 1.8s ease-in-out infinite;
}
@keyframes koz-breathe {
  50% {
    opacity: 0.45;
  }
}
:root[data-motion="reduced"] .koz-state::after,
:root[data-motion="reduced"] .koz-breathe,
:root[data-motion="reduced"] .koz-dots i {
  animation: none;
}
:root[data-motion="reduced"] .koz-swap-enter-active,
:root[data-motion="reduced"] .koz-swap-leave-active {
  transition: none;
}
</style>
