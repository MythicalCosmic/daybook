/**
 * One camera's live video, for the big view (docs/KOZ.md §13.4). While it is wanted and the tab is
 * visible it asks `cameras/<id>/video/` every 500 ms, one request at a time: each call keeps the
 * camera watched as video (the box sends it only then), brings a fresh token, and the latest boxes
 * to draw over the picture (`meta`). When the answer offers a video, it plays it over WHEP
 * (lib/whep.ts) on the given <video>.
 *
 * `playing` turns true once the <video> shows frames (requestVideoFrameCallback, else the
 * `playing` event and the decoded-frame count), and false again after 2 s without one, so the relay
 * pictures can come back while the video may still recover. With no frame for 5 s, or when the
 * connection fails, the session ends and the video is tried again after 5 s, then 10, 20, up to
 * 60. During that wait `video/` isn't asked at all, so the box stops sending a video nobody can
 * see (a network that blocks WebRTC); the relay pictures carry the boxes meanwhile. Once the wait
 * is over, asking again is what asks the box to send. A 404 from the relay ("no stream is
 * available on path") in the first 15 s of asking only means the box hasn't started sending yet
 * (it takes 2–5 s): that one is tried again every second, still asking. Without a video on offer
 * (no relay, a demo or older box) it asks only every 15 s.
 */
import { useDocumentVisibility } from "@vueuse/core";
import { computed, getCurrentScope, onScopeDispose, ref, shallowRef, toValue, watch, type MaybeRefOrGetter } from "vue";

import { isApiError } from "@/api/http";
import { useCompanyId } from "@/stores/company";

import { getVideo } from "../api";
import type { VideoFeed, VideoSource } from "../types";
import { WhepError, playWhep, type WhepSession } from "./whep";

export type VideoStatus = "idle" | "unavailable" | "connecting" | "playing" | "stalled" | "retrying" | "denied" | "error";

/** The latest boxes, to draw over the video. */
export type VideoMeta = Omit<VideoFeed, "video">;

const POLL_MS = 500;
/** No video on offer: often enough to notice one appearing. */
const IDLE_POLL_MS = 15_000;
const ERROR_POLL_MS = 3_000;
/** How often the frames are checked. */
const CHECK_MS = 500;
/** No new frame for this long: the picture has stopped (`playing` turns false, the session stays). */
const STALL_MS = 2_000;
/** No new frame for this long (or none this long after connecting): the session ends. */
const DEAD_MS = 5_000;
const RETRY_MS = 5_000;
const RETRY_MAX_MS = 60_000;
/** A video that played this long: its failure starts the backoff again from 5 s. */
const STEADY_MS = 30_000;
/** A 404 this soon after the video was offered (again): the box hasn't started sending yet. */
const STARTUP_MS = 15_000;
const STARTUP_RETRY_MS = 1_000;

export function useLiveVideo(
  cameraId: MaybeRefOrGetter<number | null>,
  options: { enabled?: MaybeRefOrGetter<boolean>; element?: MaybeRefOrGetter<HTMLVideoElement | null | undefined> } = {},
) {
  const companyId = useCompanyId();
  const visibility = useDocumentVisibility();
  const stream = shallowRef<MediaStream | null>(null);
  const playing = ref(false);
  const meta = shallowRef<VideoMeta | null>(null);
  /** `Date.now()` when `meta` arrived: the waits tick from it. */
  const receivedAt = ref(0);
  /** Milliseconds between the last two `meta`, for the glide. */
  const interval = ref<number | null>(null);
  const status = ref<VideoStatus>("idle");
  const active = computed(() => !!toValue(cameraId) && (toValue(options.enabled) ?? true) && visibility.value !== "hidden" && companyId.value > 0);

  // The poll, as useFramePoll's.
  let run = 0;
  let request: AbortController | null = null;
  let pollTimer: ReturnType<typeof setTimeout> | undefined;
  let lastMetaAt: number | null = null;

  // The video.
  /** The latest offer (its token is fresh). */
  let source: VideoSource | null = null;
  let session: WhepSession | null = null;
  let connecting: AbortController | null = null;
  /** Bumped when a session starts or ends: the callbacks of an older one do nothing. */
  let generation = 0;
  let retryAt = 0;
  /** A failed video's backoff: until then `video/` isn't asked, so the box stops sending it. */
  let pausedUntil = 0;
  let failures = 0;
  /** When the video was offered since asking (re)started (`performance.now()`), and when it began
   * to play. */
  let offeredAt: number | null = null;
  let playingSince: number | null = null;
  let lastFrameAt = 0;
  let checkTimer: ReturnType<typeof setInterval> | undefined;
  let unwatchFrames: (() => void) | null = null;
  /** Without requestVideoFrameCallback: counts the decoded frames on each check. */
  let sample: (() => void) | null = null;

  async function loop(id: number, camera: number): Promise<void> {
    while (id === run) {
      const paused = pausedUntil - performance.now();
      if (paused > 0) {
        await new Promise<void>((resolve) => (pollTimer = setTimeout(resolve, paused)));
        // Asking again asks the box to send: its start-up gets its 404s again.
        offeredAt = null;
        continue;
      }
      const started = performance.now();
      request = new AbortController();
      let wait = POLL_MS;
      try {
        const feed = await getVideo(companyId.value, camera, request.signal);
        if (id !== run) return;
        take(feed);
        if (!source && !session) wait = IDLE_POLL_MS;
      } catch (error) {
        if (id !== run || (error instanceof DOMException && error.name === "AbortError")) return;
        if (isApiError(error) && error.status === 403) {
          endVideo();
          status.value = "denied";
          return;
        }
        // A server without the endpoint (404) has no video to offer; anything else is tried again soon.
        const missing = isApiError(error) && error.status === 404;
        if (!session) status.value = missing ? "unavailable" : "error";
        wait = missing ? IDLE_POLL_MS : ERROR_POLL_MS;
      }
      const spent = performance.now() - started;
      await new Promise<void>((resolve) => (pollTimer = setTimeout(resolve, Math.max(0, wait - spent))));
    }
  }

  function take(feed: VideoFeed): void {
    const at = feed.at ?? null;
    if (!meta.value || at !== meta.value.at) {
      const now = performance.now();
      if (lastMetaAt !== null) interval.value = now - lastMetaAt;
      lastMetaAt = now;
      // The browser's wall clock, as the one-second clock the waits tick on.
      receivedAt.value = Date.now();
      meta.value = { at, w: feed.w ?? null, h: feed.h ?? null, people: feed.people ?? [] };
    }
    source = feed.video ?? null;
    if (!source) {
      // A video that plays goes on: if it really stopped, its frames say so.
      if (!session && !connecting) status.value = "unavailable";
      return;
    }
    offeredAt ??= performance.now();
    if (!session && !connecting && performance.now() >= retryAt) void connect(source);
  }

  async function connect(offer: VideoSource): Promise<void> {
    const mine = ++generation;
    const controller = new AbortController();
    connecting = controller;
    if (!playing.value) status.value = "connecting";
    try {
      const next = await playWhep(offer.whep, offer.token, { signal: controller.signal, onEnd: () => mine === generation && fail() });
      if (mine !== generation) {
        next.close();
        return;
      }
      connecting = null;
      session = next;
      // The first frame has DEAD_MS from now.
      lastFrameAt = performance.now();
      stream.value = next.stream;
      attach();
      checkTimer = setInterval(check, CHECK_MS);
    } catch (error) {
      if (mine !== generation) return;
      connecting = null;
      fail(error instanceof WhepError ? error.status : null);
    }
  }

  /** Puts the stream on the <video> and notes the frames it shows. */
  function attach(): void {
    const el = toValue(options.element) ?? null;
    const next = stream.value;
    if (!el || !next) return;
    unwatchFrames?.();
    el.muted = true;
    if (el.srcObject !== next) el.srcObject = next;
    // Muted, so the browser lets it start by itself; a refusal shows as frames that never come.
    try {
      (el.play() as Promise<void> | undefined)?.catch(() => undefined);
    } catch {
      // Not a media element that plays (a test's).
    }
    unwatchFrames = watchFrames(el, generation);
  }

  function watchFrames(el: HTMLVideoElement, mine: number): () => void {
    const seen = () => {
      if (mine !== generation) return;
      lastFrameAt = performance.now();
      if (playing.value) return;
      playing.value = true;
      playingSince ??= lastFrameAt;
      status.value = "playing";
    };
    if (typeof el.requestVideoFrameCallback === "function") {
      let handle = 0;
      const frame = () => {
        seen();
        handle = el.requestVideoFrameCallback(frame);
      };
      handle = el.requestVideoFrameCallback(frame);
      return () => el.cancelVideoFrameCallback(handle);
    }
    // Older browsers: the `playing` event, then each check reads how many frames were decoded.
    let count = 0;
    sample = () => {
      const quality = el.getVideoPlaybackQuality?.();
      if (!quality) {
        if (!el.paused) seen();
      } else if (quality.totalVideoFrames > count) {
        count = quality.totalVideoFrames;
        seen();
      }
    };
    el.addEventListener("playing", seen);
    return () => {
      el.removeEventListener("playing", seen);
      sample = null;
    };
  }

  function check(): void {
    sample?.();
    const quiet = performance.now() - lastFrameAt;
    if (quiet > DEAD_MS) fail();
    else if (playing.value && quiet > STALL_MS) {
      playing.value = false;
      status.value = "stalled";
    }
  }

  /** The video failed or stopped: it ends, and is tried again after the backoff. */
  function fail(httpStatus: number | null = null): void {
    const now = performance.now();
    if (playingSince !== null && now - playingSince >= STEADY_MS) failures = 0;
    endVideo();
    const notYet = httpStatus === 404 && offeredAt !== null && now - offeredAt < STARTUP_MS;
    retryAt = now + (notYet ? STARTUP_RETRY_MS : Math.min(RETRY_MAX_MS, RETRY_MS * 2 ** failures));
    // A box only starting to send is asked on (that is what starts it); a real failure waits
    // without asking.
    if (!notYet) {
      failures++;
      pausedUntil = retryAt;
    }
    status.value = "retrying";
  }

  /** Closes the session. The <video> keeps its last picture until the next stream. */
  function endVideo(): void {
    generation++;
    connecting?.abort();
    connecting = null;
    session?.close();
    session = null;
    clearInterval(checkTimer);
    unwatchFrames?.();
    unwatchFrames = null;
    stream.value = null;
    playing.value = false;
    playingSince = null;
  }

  function stop(): void {
    run++;
    request?.abort();
    request = null;
    clearTimeout(pollTimer);
    endVideo();
    source = null;
    retryAt = 0;
    pausedUntil = 0;
    failures = 0;
    offeredAt = null;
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
      if (!on || !camera) {
        status.value = "idle";
        return;
      }
      status.value = "connecting";
      void loop(run, camera);
    },
    { immediate: true },
  );
  watch(() => toValue(options.element), attach);

  if (getCurrentScope()) onScopeDispose(stop);
  return { stream, playing, meta, receivedAt, interval, status, active };
}
