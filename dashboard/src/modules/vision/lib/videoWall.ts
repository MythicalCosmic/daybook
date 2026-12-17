/**
 * The wall's video, asked for in one go (docs/KOZ.md §13.4a). Every picture on screen that wants
 * its camera's `sd` video registers here (a wall tile, the focus view's rail, the TV's small
 * frames, and the camera in focus while it still shows its tile's video); every 2 s, one request at
 * a time, `POST videos/` asks for them: at most 12 on a big screen and 6 on a phone, the largest
 * first (then from the top left). Each answer goes to the pool: `offer` with the address and a fresh
 * token, or `deny` with why. A camera whose video is backing off isn't asked for (the box stops
 * sending what nobody can see); one beyond the cap is `limited` and keeps its pictures.
 *
 * It asks at once (within ~50 ms) when a new camera wants video, so a tile scrolled into view or a
 * camera opened starts in about a second, but never more than twice a second. When every camera
 * was refused for a reason that lasts (their box is offline, or a 0.3 box that sends no video to
 * the wall) it asks every 10 s instead. A server without the endpoint (404) is asked again every
 * 30 s; a refusal (403) stops it.
 */
import { useDocumentVisibility } from "@vueuse/core";
import { computed, inject, onScopeDispose, provide, ref, shallowRef, toValue, watch, type InjectionKey, type MaybeRefOrGetter, type Ref, type ShallowRef } from "vue";

import { isApiError } from "@/api/http";
import { useCompanyId } from "@/stores/company";

import { askVideos } from "../api";
import { PACE } from "./pace";
import { videoPool, type VideoPool } from "./videoPool";

/** Where a picture is on screen, for "the largest first". */
export interface TilePlace {
  width: number;
  height: number;
  top: number;
  left: number;
}

export interface VideoWall {
  /** A picture on screen wants this camera's sd video; returns the way to let go. */
  register(camera: number, place: () => TilePlace | null): () => void;
  /** Cameras on screen that want video but weren't asked for: beyond the cap. */
  readonly limited: Readonly<ShallowRef<ReadonlySet<number>>>;
  /** Some picture of this wall plays its video (or is starting it): the others' pictures can
   * come slower (lib/pace.ts). */
  readonly hasVideo: Readonly<Ref<boolean>>;
}

export interface VideoWallOptions {
  /** Ask at all (`vision.video`, a company, nothing covering the page). */
  enabled?: MaybeRefOrGetter<boolean>;
  /** At most this many cameras: 12 on a big screen, 6 on a phone. */
  cap: MaybeRefOrGetter<number>;
  pool?: VideoPool;
}

const ASK_MS = PACE.wallAsk;
const MIN_GAP_MS = PACE.wallMinGap;
const DEBOUNCE_MS = PACE.wallDebounce;
const ERROR_MS = PACE.wallError;
const MISSING_MS = PACE.wallMissing;
const LASTING_MS = PACE.wallLasting;
/** Refusals that last: their box is offline, or sends no video to the wall (a 0.3 box). */
const LASTING = new Set(["offline", "no_video"]);

const KEY: InjectionKey<VideoWall> = Symbol("koz-video-wall");

export function createVideoWall(options: VideoWallOptions): VideoWall {
  const pool = options.pool ?? videoPool();
  const companyId = useCompanyId();
  const visibility = useDocumentVisibility();
  const tiles = new Map<symbol, { camera: number; place: () => TilePlace | null }>();
  /** Bumped when a picture comes or goes, so `hasVideo` reads the tiles again. */
  const registered = ref(0);
  const limited = shallowRef<ReadonlySet<number>>(new Set());
  const hasVideo = computed(() => {
    void registered.value;
    for (const { camera } of tiles.values()) {
      const phase = pool.peek(camera, "sd")?.phase;
      if (phase === "playing" || phase === "stalled" || phase === "starting") return true;
    }
    return false;
  });
  const active = computed(() => (toValue(options.enabled) ?? true) && visibility.value !== "hidden" && companyId.value > 0);

  let timer: ReturnType<typeof setTimeout> | undefined;
  let dueAt = Infinity;
  let request: AbortController | null = null;
  let lastAskAt = -Infinity;
  /** When the next regular ask is due (2 s after the last, 10 s when everything was refused). */
  let regularAt = 0;
  let quietUntil = 0;
  let stopped = false;
  /** What the last ask was for, so a newcomer is noticed. */
  let asked = new Set<number>();

  const now = () => performance.now();

  function schedule(delay: number): void {
    clearTimeout(timer);
    dueAt = now() + delay;
    timer = setTimeout(() => {
      timer = undefined;
      dueAt = Infinity;
      void ask();
    }, Math.max(0, delay));
  }

  /** The cameras to ask for now, the largest first, and those left out by the cap. */
  function pick(): { list: number[]; left: Set<number> } {
    const best = new Map<number, { area: number; top: number; left: number }>();
    for (const { camera, place } of tiles.values()) {
      if (!pool.wanted(camera, "sd")) continue;
      const box = place();
      const area = box ? Math.max(0, box.width) * Math.max(0, box.height) : 0;
      const before = best.get(camera);
      if (!before || area > before.area) best.set(camera, { area, top: box?.top ?? 0, left: box?.left ?? 0 });
    }
    const sorted = [...best.entries()]
      .sort(([a, x], [b, y]) => y.area - x.area || x.top - y.top || x.left - y.left || a - b)
      .map(([camera]) => camera);
    const cap = Math.max(0, Math.floor(toValue(options.cap)));
    return { list: sorted.slice(0, cap), left: new Set(sorted.slice(cap)) };
  }

  async function ask(): Promise<void> {
    if (!active.value || stopped || request) return;
    const { list, left } = pick();
    if (!sameSet(left, limited.value)) limited.value = left;
    if (!list.length) {
      asked = new Set();
      return;
    }
    request = new AbortController();
    lastAskAt = now();
    asked = new Set(list);
    let next: number = ASK_MS;
    try {
      const answer = await askVideos(companyId.value, { sd: list }, request.signal);
      let lasting = 0;
      for (const camera of list) {
        const given = answer.videos?.[String(camera)]?.sd;
        const denied = answer.denied?.[String(camera)];
        if (given) pool.offer(camera, "sd", given);
        else if (denied) {
          pool.deny(camera, "sd", denied);
          if (LASTING.has(denied)) lasting++;
        }
      }
      if (lasting === list.length) next = LASTING_MS;
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return;
      if (isApiError(error) && error.status === 403) {
        stopped = true;
        return;
      }
      next = isApiError(error) && error.status === 404 ? MISSING_MS : ERROR_MS;
      quietUntil = now() + next;
    } finally {
      request = null;
    }
    regularAt = lastAskAt + next;
    if (!active.value || !tiles.size) return;
    // A camera that came on screen during the ask doesn't wait the whole 2 s.
    const waiting = next === ASK_MS && pick().list.some((camera) => !asked.has(camera));
    schedule(waiting ? Math.max(DEBOUNCE_MS, lastAskAt + MIN_GAP_MS - now()) : next);
  }

  /** Something changed: ask soon if a camera wants video that the last ask didn't have. */
  function nudge(): void {
    if (!active.value || stopped) return;
    const { list, left } = pick();
    if (!sameSet(left, limited.value)) limited.value = left;
    const fresh = list.some((camera) => !asked.has(camera));
    const at = fresh ? Math.max(now() + DEBOUNCE_MS, lastAskAt + MIN_GAP_MS, quietUntil) : Math.max(regularAt, quietUntil);
    if (list.length && !request && at < dueAt) schedule(at - now());
  }

  watch(active, (on) => {
    if (on) return nudge();
    clearTimeout(timer);
    timer = undefined;
    dueAt = Infinity;
    request?.abort();
    request = null;
  });
  watch(() => pool.version.value, nudge);
  watch(companyId, () => {
    stopped = false;
    quietUntil = 0;
    asked = new Set();
  });
  onScopeDispose(() => {
    clearTimeout(timer);
    request?.abort();
  });

  return {
    register(camera, place) {
      const id = Symbol(camera);
      tiles.set(id, { camera, place });
      registered.value++;
      nudge();
      return () => {
        if (!tiles.delete(id)) return;
        registered.value++;
        if (!tiles.size) limited.value = new Set();
      };
    },
    limited,
    hasVideo,
  };
}

/** On the live page: every picture below asks through this one. */
export function provideVideoWall(options: VideoWallOptions): VideoWall {
  const wall = createVideoWall(options);
  provide(KEY, wall);
  return wall;
}

/** In a picture: null outside a page that asks for the wall's video (it keeps its pictures). */
export function useVideoWall(): VideoWall | null {
  return inject(KEY, null);
}

function sameSet(a: ReadonlySet<number>, b: ReadonlySet<number>): boolean {
  if (a.size !== b.size) return false;
  for (const value of a) if (!b.has(value)) return false;
  return true;
}
