/**
 * Box-direct for one live page (docs/KOZ.md §12). It asks the Ko‘z box on this PC who it is
 * (`/local/hello`); when the box is the one paired with this company, the pictures of the cameras
 * on screen come straight from it: one stream for the wall (8 a second each) and one for the
 * camera in focus (up to 15 a second, wider), each frame with the boxes found on that very
 * picture. Frames go to the pictures that asked for their camera. While the box doesn't answer,
 * nothing changes: the pictures keep coming through Daybook (`useFramePoll`), and the box is asked
 * again every 30 s. The page provides it; pictures inject it.
 */
import { useDocumentVisibility } from "@vueuse/core";
import { computed, inject, onScopeDispose, provide, ref, shallowRef, toValue, watch, type ComputedRef, type InjectionKey, type MaybeRefOrGetter, type Ref, type ShallowRef } from "vue";

import { FIXTURES } from "../mode";
import type { BoxHello, Camera, DirectMeta, HeatGrid } from "../types";
import { BOX_ORIGIN, FOCUS, WALL, backoffMs, directAllowed, directKeys, parseHello, readFlag, streamGroups, streamUrl } from "./boxDirect";
import { StreamParser, frameMeta, isPing } from "./boxStream";
import { isHeatGrid } from "./heat";

export type Tier = "wall" | "focus";
export type BoxState = "off" | "probing" | "ready" | "unavailable";

export interface DirectFrame {
  meta: DirectMeta;
  /** The JPEG, for a canvas to decode (`createImageBitmap`). */
  blob: Blob;
  /** A `blob:` URL of the JPEG, made when first asked for and revoked a few seconds after the
   * camera's next frame. */
  readonly src: string;
  /** `Date.now()` when it arrived: the waits tick from it. */
  receivedAt: number;
  /** Milliseconds since the camera's previous frame (`performance.now()`), for the glide. */
  gap: number | null;
}

export type FrameListener = (frame: DirectFrame) => void;

/** How the hub reaches the box: over HTTP, or the dev fake box in fixture mode. */
export interface BoxTransport {
  hello(signal: AbortSignal): Promise<unknown>;
  stream(keys: string[], fps: number, width: number, signal: AbortSignal): Promise<ReadableStream<Uint8Array>>;
  heat(key: string, signal: AbortSignal): Promise<unknown>;
}

export function httpTransport(base = BOX_ORIGIN): BoxTransport {
  const get = async (url: string, signal: AbortSignal) => {
    const response = await fetch(url, { signal, cache: "no-store", credentials: "omit" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response;
  };
  return {
    hello: async (signal) => (await get(`${base}/local/hello`, signal)).json(),
    async stream(keys, fps, width, signal) {
      const response = await get(streamUrl(base, keys, fps, width), signal);
      if (!response.body) throw new Error("no body");
      return response.body;
    },
    heat: async (key, signal) => (await get(`${base}/local/heatmap?key=${encodeURIComponent(key)}`, signal)).json(),
  };
}

export interface BoxStats {
  frames: number;
  bytes: number;
  since: number;
  byKey: Map<string, number>;
}

export interface BoxDirect {
  state: Readonly<Ref<BoxState>>;
  hello: Readonly<ShallowRef<BoxHello | null>>;
  /** Daybook camera id → the box's key, for the cameras this box streams. Empty unless ready. */
  keys: ComputedRef<Map<number, string>>;
  subscribe(key: string, tier: Tier, listener: FrameListener): () => void;
  latest(key: string): DirectFrame | null;
  heat(key: string): Promise<HeatGrid | null>;
  stats: BoxStats;
}

const HELLO_TIMEOUT_MS = 1_000;
/** A refresh may take longer while the box is busy with 24 cameras. */
const REFRESH_TIMEOUT_MS = 3_000;
const RETRY_MS = 30_000;
const REFRESH_MS = 60_000;
const RETIRE_MS = 3_000;
const SYNC_MS = 150;

/** A frame whose object URL is made only if a picture asks for it (an <img>; a canvas doesn't). */
class Shot implements DirectFrame {
  private url: string | null = null;
  constructor(
    readonly meta: DirectMeta,
    readonly blob: Blob,
    readonly receivedAt: number,
    readonly gap: number | null,
  ) {}
  get src(): string {
    this.url ??= URL.createObjectURL(this.blob);
    return this.url;
  }
  release(): void {
    if (this.url) URL.revokeObjectURL(this.url);
    this.url = null;
  }
}

interface Run {
  keys: string[];
  fps: number;
  width: number;
  controller: AbortController;
  attempt: number;
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => (clearTimeout(timer), resolve()), { once: true });
  });
}

/** The dev fake box (fixture mode only). The guard is written out so a build drops the import. */
function fixtureTransport(): BoxTransport | null {
  if (!(import.meta.env.DEV && import.meta.env.VITE_VISION_FIXTURES === "1")) return null;
  const load = () => import("../fixtures/box").then((module) => module.fixtureTransport());
  return {
    hello: async (signal) => (await load()).hello(signal),
    stream: async (keys, fps, width, signal) => (await load()).stream(keys, fps, width, signal),
    heat: async (key, signal) => (await load()).heat(key, signal),
  };
}

/** How often the audit log hears again that a camera is being watched straight from the box. */
export const VIEW_NOTE_MS = 10 * 60_000;

export interface BoxDirectOptions {
  transport?: BoxTransport;
  allowed?: boolean;
  /** A camera's pictures started (or are still) arriving from the box: at most once per camera
   * every VIEW_NOTE_MS, for the audit log (docs/KOZ.md §8, §12). */
  onView?: (cameraId: number) => void;
}

export function createBoxDirect(cameras: MaybeRefOrGetter<readonly Camera[] | undefined>, options: BoxDirectOptions = {}): BoxDirect {
  const transport = options.transport ?? ((FIXTURES && readFlag() !== "0" && fixtureTransport()) || httpTransport());
  const allowed = options.allowed ?? (typeof location !== "undefined" && (FIXTURES ? readFlag() !== "0" : directAllowed(location.hostname, readFlag())));
  const state = ref<BoxState>(allowed ? "probing" : "off");
  const hello = shallowRef<BoxHello | null>(null);
  const keys = computed(() => directKeys(toValue(cameras) ?? [], state.value === "ready" ? hello.value : null));
  const visibility = useDocumentVisibility();
  const stats: BoxStats = { frames: 0, bytes: 0, since: performance.now(), byKey: new Map() };

  const subs = new Map<string, Record<Tier, Set<FrameListener>>>();
  const latest = new Map<string, Shot>();
  const lastAt = new Map<string, number>();
  const retired: Array<{ shot: Shot; at: number }> = [];
  const runs = new Map<string, Run>();
  const noted = new Map<string, number>();
  let disposed = false;
  let helloTimer: ReturnType<typeof setTimeout> | undefined;
  let syncTimer: ReturnType<typeof setTimeout> | undefined;
  let sweepTimer: ReturnType<typeof setInterval> | undefined;
  let misses = 0;

  async function probe(): Promise<void> {
    if (disposed || !allowed) return;
    clearTimeout(helloTimer);
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), state.value === "ready" ? REFRESH_TIMEOUT_MS : HELLO_TIMEOUT_MS);
    try {
      const next = parseHello(await transport.hello(controller.signal));
      if (disposed) return;
      misses = 0;
      hello.value = next;
      state.value = next.agent ? "ready" : "unavailable";
      helloTimer = setTimeout(probe, next.agent ? REFRESH_MS : RETRY_MS);
    } catch {
      if (disposed) return;
      misses++;
      // One slow answer while streaming doesn't drop the box: the next try comes soon.
      if (state.value === "ready" && misses < 2) {
        helloTimer = setTimeout(probe, 5_000);
        return;
      }
      hello.value = null;
      state.value = "unavailable";
      helloTimer = setTimeout(probe, RETRY_MS);
    } finally {
      clearTimeout(timeout);
    }
  }

  function wanted(): Map<string, Omit<Run, "controller" | "attempt">> {
    const focus = new Set<string>();
    const wall = new Set<string>();
    for (const [key, tiers] of subs) {
      if (tiers.focus.size) focus.add(key);
      else if (tiers.wall.size) wall.add(key);
    }
    const cap = Math.max(1, hello.value?.max_fps ?? FOCUS.fps);
    const out = new Map<string, Omit<Run, "controller" | "attempt">>();
    for (const group of streamGroups(focus)) out.set(`focus:${group.join(",")}`, { keys: group, fps: Math.min(FOCUS.fps, cap), width: FOCUS.width });
    for (const group of streamGroups(wall)) out.set(`wall:${group.join(",")}`, { keys: group, fps: Math.min(WALL.fps, cap), width: WALL.width });
    return out;
  }

  function sync(): void {
    clearTimeout(syncTimer);
    syncTimer = setTimeout(apply, SYNC_MS);
  }

  function apply(): void {
    const on = !disposed && state.value === "ready" && visibility.value !== "hidden";
    const want = on ? wanted() : new Map<string, Omit<Run, "controller" | "attempt">>();
    for (const [id, run] of runs) {
      if (want.has(id)) continue;
      run.controller.abort();
      runs.delete(id);
    }
    for (const [id, spec] of want) {
      if (runs.has(id)) continue;
      const run: Run = { ...spec, controller: new AbortController(), attempt: 0 };
      runs.set(id, run);
      void loop(run);
    }
  }

  async function loop(run: Run): Promise<void> {
    const { signal } = run.controller;
    while (!signal.aborted) {
      const parser = new StreamParser();
      try {
        const body = await transport.stream(run.keys, run.fps, run.width, signal);
        const reader = body.getReader();
        signal.addEventListener("abort", () => void reader.cancel().catch(() => undefined), { once: true });
        for (;;) {
          const { value, done } = await reader.read();
          if (done || signal.aborted) break;
          if (!value?.length) continue;
          const messages = parser.push(value);
          if (messages.length) run.attempt = 0;
          for (const message of messages) {
            if (isPing(message.meta)) continue;
            const meta = frameMeta(message.meta);
            if (meta && message.jpeg.length) deliver(meta, message.jpeg);
          }
        }
      } catch {
        // A broken or refused stream: try again below.
      }
      if (signal.aborted) return;
      run.attempt++;
      // Three tries in a row without a frame: is the box still there?
      if (run.attempt === 3) void probe();
      await sleep(backoffMs(run.attempt - 1), signal);
    }
  }

  function deliver(meta: DirectMeta, jpeg: Uint8Array): void {
    const now = performance.now();
    const before = lastAt.get(meta.key);
    lastAt.set(meta.key, now);
    stats.frames++;
    stats.bytes += jpeg.length;
    stats.byKey.set(meta.key, (stats.byKey.get(meta.key) ?? 0) + 1);
    const tiers = subs.get(meta.key);
    if (!tiers || (!tiers.wall.size && !tiers.focus.size)) return;
    noteView(meta.key, now);
    const blob = new Blob([jpeg as Uint8Array<ArrayBuffer>], { type: "image/jpeg" });
    const previous = latest.get(meta.key);
    if (previous) retire(previous);
    const frame = new Shot(meta, blob, Date.now(), before === undefined ? null : now - before);
    latest.set(meta.key, frame);
    for (const listener of tiers.focus) listener(frame);
    for (const listener of tiers.wall) listener(frame);
  }

  function noteView(key: string, now: number): void {
    if (!options.onView) return;
    const last = noted.get(key);
    if (last !== undefined && now - last < VIEW_NOTE_MS) return;
    noted.set(key, now);
    for (const [cameraId, boxKey] of keys.value) {
      if (boxKey === key) options.onView(cameraId);
    }
  }

  function retire(shot: Shot): void {
    retired.push({ shot, at: Date.now() });
    sweepTimer ??= setInterval(sweep, 1_000);
  }

  function sweep(): void {
    const now = Date.now();
    while (retired.length && now - retired[0]!.at > RETIRE_MS) retired.shift()!.shot.release();
    if (!retired.length) {
      clearInterval(sweepTimer);
      sweepTimer = undefined;
    }
  }

  function subscribe(key: string, tier: Tier, listener: FrameListener): () => void {
    let tiers = subs.get(key);
    if (!tiers) subs.set(key, (tiers = { wall: new Set(), focus: new Set() }));
    tiers[tier].add(listener);
    const last = latest.get(key);
    // The picture it has already, at once (a tile scrolled back into view, the camera opened).
    if (last) queueMicrotask(() => tiers![tier].has(listener) && listener(last));
    sync();
    return () => {
      tiers![tier].delete(listener);
      if (!tiers!.wall.size && !tiers!.focus.size) subs.delete(key);
      sync();
    };
  }

  async function heat(key: string): Promise<HeatGrid | null> {
    if (state.value !== "ready") return null;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), REFRESH_TIMEOUT_MS);
    try {
      const raw = await transport.heat(key, controller.signal);
      return isHeatGrid(raw) ? raw : null;
    } catch {
      return null;
    } finally {
      clearTimeout(timeout);
    }
  }

  watch([state, visibility], apply);
  if (allowed) void probe();

  onScopeDispose(() => {
    disposed = true;
    clearTimeout(helloTimer);
    clearTimeout(syncTimer);
    clearInterval(sweepTimer);
    for (const run of runs.values()) run.controller.abort();
    runs.clear();
    for (const shot of latest.values()) shot.release();
    for (const { shot } of retired) shot.release();
    latest.clear();
    retired.length = 0;
  });

  const hub: BoxDirect = { state, hello, keys, subscribe, latest: (key) => latest.get(key) ?? null, heat, stats };
  if (import.meta.env.DEV && typeof window !== "undefined") (window as unknown as { __kozBox?: BoxDirect }).__kozBox = hub;
  return hub;
}

const KEY: InjectionKey<BoxDirect> = Symbol("koz-box-direct");

/** On the live page: one hub for every picture below it (the wall, the focus, the TV). */
export function provideBoxDirect(cameras: MaybeRefOrGetter<readonly Camera[] | undefined>, options?: BoxDirectOptions): BoxDirect {
  const hub = createBoxDirect(cameras, options);
  provide(KEY, hub);
  return hub;
}

/** In a picture: null outside a page that provides the hub (pictures then use Daybook only). */
export function useBoxDirect(): BoxDirect | null {
  return inject(KEY, null);
}
