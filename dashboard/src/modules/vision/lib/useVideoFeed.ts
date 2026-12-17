/**
 * The big picture's video (docs/KOZ.md §13.4): the camera in focus and the TV's big frame ask
 * `cameras/<id>/video/?q=hd` for themselves, one request at a time, and hand each answer to the
 * pool (the video given, with a fresh token, or why not). Every 2 s while a video plays with the
 * boxes drawn in; every 500 ms when it comes from a 0.3 box (`boxes_drawn` false), whose boxes
 * arrive with these answers (`meta`) and are drawn over it. While the video is backing off nothing
 * is asked, so the box stops sending what nobody can see; the relay pictures carry the boxes then.
 * Without video on offer it asks rarely: every 2 s when the budget is spent (it may free up), 5 s
 * when the box is offline, 15 s without a relay or from a box that sends none.
 */
import { useDocumentVisibility } from "@vueuse/core";
import { computed, getCurrentScope, onScopeDispose, ref, shallowRef, toValue, watch, type MaybeRefOrGetter } from "vue";

import { isApiError } from "@/api/http";
import { useCompanyId } from "@/stores/company";

import { getVideo } from "../api";
import type { VideoFeed, VideoQuality } from "../types";
import { PACE } from "./pace";
import type { VideoPool } from "./videoPool";

/** The latest boxes of a 0.3 box's video, to draw over it. */
export type VideoMeta = Omit<VideoFeed, "video" | "denied">;

export type FeedStatus = "idle" | "asking" | "denied" | "error";

const PLAYING_MS = PACE.feed;
const META_MS = PACE.feedMeta;
const BUDGET_MS = PACE.feedBudget;
const OFFLINE_MS = PACE.feedOffline;
const NONE_MS = PACE.feedNone;
const ERROR_MS = PACE.feedError;

/** A video Daybook offers nothing for (no relay, a demo box): the pool keeps the pictures. */
export const UNAVAILABLE = "unavailable";

export function useVideoFeed(cameraId: MaybeRefOrGetter<number | null>, options: { quality?: VideoQuality; enabled?: MaybeRefOrGetter<boolean>; pool: VideoPool }) {
  const q = options.quality ?? "hd";
  const { pool } = options;
  const companyId = useCompanyId();
  const visibility = useDocumentVisibility();
  const meta = shallowRef<VideoMeta | null>(null);
  /** `Date.now()` when `meta` arrived: the waits tick from it. */
  const receivedAt = ref(0);
  /** Milliseconds between the last two `meta`, for the glide. */
  const interval = ref<number | null>(null);
  const status = ref<FeedStatus>("idle");
  const active = computed(() => !!toValue(cameraId) && (toValue(options.enabled) ?? true) && visibility.value !== "hidden" && companyId.value > 0);

  let run = 0;
  let request: AbortController | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let wake: (() => void) | null = null;
  let lastMetaAt: number | null = null;

  /** Waits `ms`, or less when the pool starts wanting the video again (its backoff ended). */
  function pause(ms: number): Promise<void> {
    return new Promise((resolve) => {
      wake = () => {
        wake = null;
        clearTimeout(timer);
        resolve();
      };
      timer = setTimeout(() => wake?.(), ms);
    });
  }

  function take(feed: VideoFeed): void {
    const at = feed.at ?? null;
    if (at === null && meta.value === null) return;
    if (meta.value && at === meta.value.at) return;
    const now = performance.now();
    if (lastMetaAt !== null) interval.value = now - lastMetaAt;
    lastMetaAt = now;
    // The browser's wall clock, as the one-second clock the waits tick on.
    receivedAt.value = Date.now();
    meta.value = { at, w: feed.w ?? null, h: feed.h ?? null, people: feed.people ?? [] };
  }

  async function loop(id: number, camera: number): Promise<void> {
    while (id === run) {
      if (!pool.wanted(camera, q)) {
        await pause(1_000);
        continue;
      }
      const started = performance.now();
      request = new AbortController();
      let wait: number = PLAYING_MS;
      try {
        status.value = "asking";
        const feed = await getVideo(companyId.value, camera, q, request.signal);
        if (id !== run) return;
        take(feed);
        if (feed.video) {
          pool.offer(camera, q, feed.video);
          if (!feed.video.boxes_drawn) wait = META_MS;
        } else {
          const why = feed.denied ?? UNAVAILABLE;
          pool.deny(camera, q, why);
          wait = why === "budget" ? BUDGET_MS : why === "offline" ? OFFLINE_MS : NONE_MS;
        }
      } catch (error) {
        if (id !== run || (error instanceof DOMException && error.name === "AbortError")) return;
        if (isApiError(error) && error.status === 403) {
          pool.deny(camera, q, "forbidden");
          status.value = "denied";
          return;
        }
        // A server without the endpoint has no video to offer; anything else is asked again soon.
        const missing = isApiError(error) && error.status === 404;
        if (missing) pool.deny(camera, q, UNAVAILABLE);
        status.value = "error";
        wait = missing ? NONE_MS : ERROR_MS;
      } finally {
        request = null;
      }
      await pause(Math.max(0, wait - (performance.now() - started)));
    }
  }

  function stop(): void {
    run++;
    request?.abort();
    request = null;
    clearTimeout(timer);
    wake = null;
  }

  watch(
    [active, () => toValue(cameraId)],
    ([on, camera], previous) => {
      if (camera !== previous?.[1]) {
        meta.value = null;
        interval.value = null;
        lastMetaAt = null;
      }
      stop();
      status.value = "idle";
      if (!on || !camera) return;
      void loop(run, camera);
    },
    { immediate: true },
  );
  // The backoff ended: ask at once rather than at the next second.
  watch(
    () => pool.version.value,
    () => {
      const camera = toValue(cameraId);
      if (camera && pool.wanted(camera, q)) wake?.();
    },
  );

  if (getCurrentScope()) onScopeDispose(stop);
  return { meta, receivedAt, interval, status, active };
}
