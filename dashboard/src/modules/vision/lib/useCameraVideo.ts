/**
 * One picture's live video (docs/KOZ.md §13, "Playing"), from the shared pool (lib/videoPool.ts).
 *
 * - `sd` (a wall tile, the focus view's rail, the TV's small frames): the pool's sd video, asked
 *   for by the page's one `POST videos/` (lib/videoWall.ts) while the picture is on screen.
 * - `hd` (the camera in focus, the TV's big frame): its own `video/?q=hd` (lib/useVideoFeed.ts).
 *   When the camera's sd video is already in the pool (its tile played it a moment ago), that shows
 *   at once and stays asked for until the hd video presents its first frames, then it is let go.
 *
 * `shown` says which <video> shows frames now ("hd", "sd" or null: the pictures), `starting` that a
 * video is on its way ("Video starting" over the pictures), `boxesDrawn` that the shown video has
 * the boxes in its frames (nothing drawn over it but the zones), and `denied` why a picture keeps
 * its pictures (budget, offline, no_video, or `limit`: beyond the wall's cap), said quietly.
 */
import { useDocumentVisibility } from "@vueuse/core";
import { computed, onScopeDispose, shallowRef, toValue, watch, type MaybeRefOrGetter, type ShallowRef } from "vue";

import type { VideoQuality } from "../types";
import { useVideoFeed, UNAVAILABLE } from "./useVideoFeed";
import { videoPool, type VideoPool, type VideoState, type VideoUse, type VideoView } from "./videoPool";
import { useVideoWall, type TilePlace } from "./videoWall";

/** How long the sd video stays under the hd one once that shows: its cross-fade. */
const HANDOVER_MS = 400;

export interface CameraVideoOptions {
  /** "sd" or "hd", or null for no video in this picture. */
  quality: MaybeRefOrGetter<VideoQuality | null>;
  /** On screen and wanted (the page visible is checked here). */
  active: MaybeRefOrGetter<boolean>;
  /** Where the picture is, for the wall's "largest first". */
  place?: () => TilePlace | null;
  sdElement: MaybeRefOrGetter<HTMLVideoElement | null | undefined>;
  hdElement: MaybeRefOrGetter<HTMLVideoElement | null | undefined>;
  pool?: VideoPool;
}

const NONE: VideoState = { phase: "idle", stream: null, boxesDrawn: false, denied: null };

export function useCameraVideo(cameraId: MaybeRefOrGetter<number>, options: CameraVideoOptions) {
  const pool = options.pool ?? videoPool();
  const wall = useVideoWall();
  const visibility = useDocumentVisibility();
  const on = computed(() => !!toValue(options.quality) && toValue(options.active) && visibility.value !== "hidden");

  const sdUse = shallowRef<VideoUse | null>(null);
  const hdUse = shallowRef<VideoUse | null>(null);
  const sdView = shallowRef<VideoView | null>(null);
  const hdView = shallowRef<VideoView | null>(null);
  let unregister: (() => void) | null = null;
  let handover: ReturnType<typeof setTimeout> | undefined;

  function letGoSd(): void {
    clearTimeout(handover);
    handover = undefined;
    unregister?.();
    unregister = null;
    sdView.value?.detach();
    sdView.value = null;
    sdUse.value?.release();
    sdUse.value = null;
  }

  function letGoHd(): void {
    hdView.value?.detach();
    hdView.value = null;
    hdUse.value?.release();
    hdUse.value = null;
  }

  function takeSd(camera: number): void {
    sdUse.value = pool.use(camera, "sd");
    unregister = wall?.register(camera, () => options.place?.() ?? null) ?? null;
  }

  watch(
    [() => toValue(cameraId), () => toValue(options.quality), on],
    ([camera, quality, wanted]) => {
      letGoSd();
      letGoHd();
      if (!wanted || !camera || !quality) return;
      if (quality === "sd") return takeSd(camera);
      hdUse.value = pool.use(camera, "hd");
      // The tile's own video, still in the pool: it shows at once while hd starts.
      const tile = pool.peek(camera, "sd");
      if (tile?.stream && (tile.phase === "playing" || tile.phase === "stalled" || tile.phase === "starting")) takeSd(camera);
    },
    { immediate: true },
  );

  // Each <video> joins its quality's video when both are there.
  watch(
    [sdUse, () => toValue(options.sdElement) ?? null],
    ([use, el]) => {
      sdView.value?.detach();
      sdView.value = use && el ? use.attach(el) : null;
    },
    { immediate: true },
  );
  watch(
    [hdUse, () => toValue(options.hdElement) ?? null],
    ([use, el]) => {
      hdView.value?.detach();
      hdView.value = use && el ? use.attach(el) : null;
    },
    { immediate: true },
  );

  const sdShown = computed(() => !!sdView.value?.shown.value);
  const hdShown = computed(() => !!hdView.value?.shown.value);
  // Once hd shows, the sd video under it fades out and is let go.
  watch(hdShown, (shown) => {
    clearTimeout(handover);
    if (shown && sdUse.value && toValue(options.quality) === "hd") handover = setTimeout(letGoSd, HANDOVER_MS);
  });

  const feed = useVideoFeed(() => toValue(cameraId), { quality: "hd", enabled: () => on.value && toValue(options.quality) === "hd", pool });

  const state = (use: ShallowRef<VideoUse | null>) => computed<VideoState>(() => use.value?.state.value ?? NONE);
  const sd = state(sdUse);
  const hd = state(hdUse);

  /** The quality whose frames show now. */
  const shown = computed<VideoQuality | null>(() => (hdShown.value ? "hd" : sdShown.value ? "sd" : null));
  /** The sd <video> is there (the tile's video, or under the hd one while it fades out). */
  const sdNeeded = computed(() => !!sdUse.value);
  const wanted = computed<VideoState>(() => (toValue(options.quality) === "hd" ? hd.value : sd.value));
  const starting = computed(() => on.value && !shown.value && wanted.value.phase === "starting");
  const boxesDrawn = computed(() => (shown.value === "hd" ? hd.value.boxesDrawn : shown.value === "sd" ? sd.value.boxesDrawn : false));
  const denied = computed<string | null>(() => {
    if (!on.value || shown.value) return null;
    const why = wanted.value.denied;
    if (why && why !== UNAVAILABLE) return why;
    const camera = toValue(cameraId);
    if (toValue(options.quality) === "sd" && wall?.limited.value.has(camera)) return "limit";
    return null;
  });

  onScopeDispose(() => {
    letGoSd();
    letGoHd();
  });

  return {
    shown,
    starting,
    boxesDrawn,
    denied,
    sdNeeded,
    /** The 0.3 box's boxes, for the hd video without boxes drawn in. */
    meta: feed.meta,
    receivedAt: feed.receivedAt,
    interval: feed.interval,
    feedActive: feed.active,
  };
}
