/**
 * Every live video of the live view (docs/KOZ.md §13): one WHEP session (one RTCPeerConnection) per
 * camera and quality, shared by every <video> that shows it. A tile, the camera in focus and the TV
 * all `use()` an entry and `attach()` their <video> to it: the entry's MediaStream goes on each one
 * as `srcObject`, so the camera in focus shows the tile's video at once instead of starting its own.
 *
 * Entries are counted: the last view to let go leaves the video open for 10 s, so going from the
 * wall to a camera and back never starts it again. Whoever asks Daybook for the video (the wall's
 * `POST videos/`, the focus's `video/?q=hd`) hands the pool each answer: `offer()` with the WHEP
 * address and a fresh token, or `deny()` with why (budget, offline, no_video). An entry that is used
 * and offered connects; every POST takes the latest token.
 *
 * Starting: a 404 from the relay means the box hasn't started sending yet. The same offer goes again
 * every second for up to 30 s (`starting`: the views say "Video starting" over their pictures).
 * After that, or on any other failure, the video ends and is tried again after 5 s, then 10, 20, up
 * to 60 (`retrying`); meanwhile `wanted()` is false, so nobody asks for it and the box stops
 * sending a video nobody can see. A video that played 30 s starts its backoff again from 5 s.
 *
 * Frames: each attached <video> reports the frames it presents (requestVideoFrameCallback, else its
 * decoded-frame count). A view `shown` is true once its own element shows frames, and false again
 * after 2 s without one, so pictures can come back while the video may recover; with no frame for
 * 5 s (8 s for the first one) the video ends and backs off. A video nobody shows (lingering) isn't
 * judged. Every <video> is muted and inline (an iPhone plays nothing else by itself); when the
 * browser still refuses to play (Low Power Mode), the videos wait for the next tap or key instead
 * of being taken for broken.
 */
import { readonly, ref, shallowRef, type Ref, type ShallowRef } from "vue";

import type { VideoDenial, VideoQuality, VideoSource } from "../types";
import { WhepError, createWhepPlayer, type WhepEnd, type WhepPlayer } from "./whep";

export type VideoPhase =
  /** Nothing to play yet: not offered, or offered and waiting for a fresh ask after a backoff. */
  | "idle"
  /** Connecting, waiting for the box to start sending (404s), or for the first frame. */
  | "starting"
  | "playing"
  /** It played, and no frame came for 2 s: the pictures may show while it recovers. */
  | "stalled"
  /** It failed: tried again after the backoff. Nobody asks for it meanwhile. */
  | "retrying"
  /** Daybook said no (`denied`): the views keep their pictures. */
  | "denied";

export interface VideoState {
  phase: VideoPhase;
  /** The camera's video while a session is connected. */
  stream: MediaStream | null;
  /** The box drew the people's boxes into the frames (§13.3): the views draw none over it. */
  boxesDrawn: boolean;
  /** Why it isn't given, while `denied`. */
  denied: VideoDenial | string | null;
}

export interface VideoView {
  /** This very <video> presents the video's frames (one in the last 2 s). */
  readonly shown: Readonly<Ref<boolean>>;
  detach(): void;
}

export interface VideoUse {
  readonly state: Readonly<ShallowRef<VideoState>>;
  /** Shows the video on this <video> (muted, inline, playing) and follows its frames. */
  attach(el: HTMLVideoElement): VideoView;
  /** This view no longer shows it: the last one leaves it open 10 s. Once only. */
  release(): void;
}

export interface PlayerOptions {
  onEnd: (reason: WhepEnd) => void;
}

export type PlayerFactory = (url: string, options: PlayerOptions) => WhepPlayer;

export interface VideoPoolOptions {
  createPlayer?: PlayerFactory;
  /** A clock for the tests; `performance.now()`. */
  now?: () => number;
}

export interface VideoPool {
  use(camera: number, q: VideoQuality): VideoUse;
  /** An ask's answer: the video is given, with a fresh token. Ignored for an entry nobody uses. */
  offer(camera: number, q: VideoQuality, grant: VideoSource): void;
  /** An ask's answer: the video isn't given. A playing one ends (the box stops sending it). */
  deny(camera: number, q: VideoQuality, reason: VideoDenial | string): void;
  /** Should it be asked for now: someone shows it, and it isn't waiting out a failure. */
  wanted(camera: number, q: VideoQuality): boolean;
  /** An entry's state, without using it (null when there is none). */
  peek(camera: number, q: VideoQuality): Readonly<VideoState> | null;
  /** Bumped whenever an entry becomes wanted or stops being wanted, so an asker can ask at once. */
  readonly version: Readonly<Ref<number>>;
  /** Sessions open (peer connections), for the tests and the dev counter. */
  readonly open: number;
  /** Closes everything at once. */
  dispose(): void;
}

/** How long a video nobody shows stays open. */
export const LINGER_MS = 10_000;
/** The box hasn't started sending (404): the same offer again after this… */
const STARTUP_RETRY_MS = 1_000;
/** …for this long, then the video backs off like any failure. */
const STARTUP_WINDOW_MS = 30_000;
const RETRY_MS = 5_000;
const RETRY_MAX_MS = 60_000;
/** A video that played this long: its next failure starts the backoff again from 5 s. */
const STEADY_MS = 30_000;
const CHECK_MS = 500;
/** No frame for this long: the views' `shown` turns false (the session stays). */
const STALL_MS = 2_000;
/** No frame for this long, or none this long after connecting: the video ends. */
const DEAD_MS = 5_000;
const FIRST_FRAME_MS = 8_000;
/** An answer older than this isn't used to start a video (asks come every 2 s; tokens last 60 s). */
const GRANT_FRESH_MS = 20_000;

interface View {
  el: HTMLVideoElement;
  shown: Ref<boolean>;
  lastFrameAt: number;
  stream: MediaStream | null;
  stop: (() => void) | null;
  /** Without requestVideoFrameCallback: reads the decoded-frame count on each check. */
  sample: (() => void) | null;
}

interface Entry {
  key: string;
  state: ShallowRef<VideoState>;
  users: number;
  grant: VideoSource | null;
  grantAt: number;
  player: WhepPlayer | null;
  playerUrl: string | null;
  connecting: boolean;
  connected: boolean;
  /** When this start's 404s began. */
  startupSince: number | null;
  failures: number;
  playingSince: number | null;
  lastFrameAt: number;
  views: Set<View>;
  lingerTimer?: ReturnType<typeof setTimeout>;
  retryTimer?: ReturnType<typeof setTimeout>;
  startupTimer?: ReturnType<typeof setTimeout>;
  checkTimer?: ReturnType<typeof setInterval>;
}

const IDLE: VideoState = { phase: "idle", stream: null, boxesDrawn: false, denied: null };

export function createVideoPool(options: VideoPoolOptions = {}): VideoPool {
  const createPlayer = options.createPlayer ?? defaultPlayer;
  const now = options.now ?? (() => performance.now());
  const entries = new Map<string, Entry>();
  const version = ref(0);
  let open = 0;
  /** The browser refused to start a video without a gesture: the next tap or key starts them. */
  let blocked = false;

  const keyOf = (camera: number, q: VideoQuality) => `${camera}:${q}`;
  const bump = () => void version.value++;
  const set = (entry: Entry, patch: Partial<VideoState>) => (entry.state.value = { ...entry.state.value, ...patch });
  const isWanted = (entry: Entry) => entry.users > 0 && entry.state.value.phase !== "retrying";

  function entryFor(camera: number, q: VideoQuality): Entry {
    const key = keyOf(camera, q);
    let entry = entries.get(key);
    if (!entry) {
      entry = {
        key,
        state: shallowRef({ ...IDLE }),
        users: 0,
        grant: null,
        grantAt: 0,
        player: null,
        playerUrl: null,
        connecting: false,
        connected: false,
        startupSince: null,
        failures: 0,
        playingSince: null,
        lastFrameAt: 0,
        views: new Set(),
      };
      entries.set(key, entry);
    }
    return entry;
  }

  // ─── The session ─────────────────────────────────────────────────────────

  function maybeConnect(entry: Entry): void {
    if (entry.users === 0 || entry.connecting || entry.connected || entry.startupTimer) return;
    const phase = entry.state.value.phase;
    if (phase === "retrying" || phase === "denied") return;
    if (!entry.grant || now() - entry.grantAt > GRANT_FRESH_MS) return;
    void connect(entry, entry.grant);
  }

  async function connect(entry: Entry, grant: VideoSource): Promise<void> {
    let player = entry.player;
    if (!player || player.closed || entry.playerUrl !== grant.whep) {
      closePlayer(entry);
      const made: WhepPlayer = createPlayer(grant.whep, { onEnd: () => entry.player === made && fail(entry) });
      player = made;
      entry.player = made;
      entry.playerUrl = grant.whep;
      open++;
    }
    entry.connecting = true;
    if (entry.state.value.phase !== "starting") set(entry, { phase: "starting" });
    try {
      await player.connect(grant.token);
    } catch (error) {
      entry.connecting = false;
      // Closed meanwhile (let go, denied or disposed): nothing more to do.
      if (entry.player !== player) return;
      if (error instanceof WhepError && error.status === 404) {
        entry.startupSince ??= now();
        if (now() - entry.startupSince < STARTUP_WINDOW_MS) {
          entry.startupTimer = setTimeout(() => {
            entry.startupTimer = undefined;
            maybeConnect(entry);
          }, STARTUP_RETRY_MS);
          return;
        }
      }
      fail(entry);
      return;
    }
    entry.connecting = false;
    if (entry.player !== player) return;
    entry.connected = true;
    entry.startupSince = null;
    // The first frame has FIRST_FRAME_MS from now.
    entry.lastFrameAt = now();
    set(entry, { stream: player.stream });
    for (const view of entry.views) bind(entry, view, player.stream);
    entry.checkTimer = setInterval(() => check(entry), CHECK_MS);
  }

  function closePlayer(entry: Entry): void {
    clearTimeout(entry.startupTimer);
    clearInterval(entry.checkTimer);
    entry.startupTimer = entry.checkTimer = undefined;
    entry.connecting = entry.connected = false;
    entry.startupSince = null;
    entry.playingSince = null;
    if (entry.player) {
      entry.player.close();
      open--;
    }
    entry.player = null;
    entry.playerUrl = null;
    for (const view of entry.views) {
      view.shown.value = false;
      view.stop?.();
      view.stop = view.sample = null;
    }
  }

  /** The video failed or stopped: it ends, and is tried again after the backoff. */
  function fail(entry: Entry): void {
    const at = now();
    if (entry.playingSince !== null && at - entry.playingSince >= STEADY_MS) entry.failures = 0;
    closePlayer(entry);
    const wait = Math.min(RETRY_MAX_MS, RETRY_MS * 2 ** entry.failures);
    entry.failures++;
    // The next start needs a fresh answer: by then this token may be too old.
    entry.grant = null;
    set(entry, { phase: "retrying", stream: null });
    clearTimeout(entry.retryTimer);
    entry.retryTimer = setTimeout(() => {
      entry.retryTimer = undefined;
      set(entry, { phase: "idle" });
      bump();
      maybeConnect(entry);
    }, wait);
    bump();
  }

  function destroy(entry: Entry): void {
    closePlayer(entry);
    clearTimeout(entry.lingerTimer);
    clearTimeout(entry.retryTimer);
    for (const view of entry.views) view.stop?.();
    entry.views.clear();
    entries.delete(entry.key);
    bump();
  }

  // ─── Frames ──────────────────────────────────────────────────────────────

  function check(entry: Entry): void {
    const at = now();
    for (const view of entry.views) view.sample?.();
    // Nobody shows it (it lingers), or the browser waits for a tap: nothing to judge by.
    if (!entry.views.size || blocked) {
      entry.lastFrameAt = at;
      return;
    }
    for (const view of entry.views) if (view.shown.value && at - view.lastFrameAt > STALL_MS) view.shown.value = false;
    const quiet = at - entry.lastFrameAt;
    if (quiet > (entry.playingSince === null ? FIRST_FRAME_MS : DEAD_MS)) {
      fail(entry);
      return;
    }
    if (entry.state.value.phase === "playing" && quiet > STALL_MS) set(entry, { phase: "stalled" });
  }

  function noteFrame(entry: Entry, view: View): void {
    if (!entry.connected || view.stream !== entry.player?.stream) return;
    const at = now();
    view.lastFrameAt = entry.lastFrameAt = at;
    if (!view.shown.value) view.shown.value = true;
    if (entry.state.value.phase !== "playing") {
      entry.playingSince ??= at;
      set(entry, { phase: "playing" });
    }
  }

  function bind(entry: Entry, view: View, stream: MediaStream): void {
    const { el } = view;
    view.stop?.();
    view.shown.value = false;
    view.stream = stream;
    if (el.srcObject !== stream) el.srcObject = stream;
    play(el);
    const watched = watchFrames(el, () => noteFrame(entry, view));
    view.stop = watched.stop;
    view.sample = watched.sample;
  }

  function play(el: HTMLVideoElement): void {
    try {
      const started = el.play() as Promise<void> | undefined;
      started?.catch((error: unknown) => {
        // An iPhone in Low Power Mode, or a browser that wants a gesture: the next one starts them.
        if ((error as { name?: string } | null)?.name === "NotAllowedError") waitForGesture();
      });
    } catch {
      // Not a media element that plays (a test's).
    }
  }

  function waitForGesture(): void {
    if (blocked || typeof document === "undefined") return;
    blocked = true;
    const resume = () => {
      blocked = false;
      for (const name of GESTURES) document.removeEventListener(name, resume, true);
      for (const entry of entries.values()) for (const view of entry.views) if (view.stream) play(view.el);
    };
    for (const name of GESTURES) document.addEventListener(name, resume, true);
  }

  // ─── The pool ────────────────────────────────────────────────────────────

  function use(camera: number, q: VideoQuality): VideoUse {
    const entry = entryFor(camera, q);
    clearTimeout(entry.lingerTimer);
    entry.lingerTimer = undefined;
    entry.users++;
    if (entry.users === 1) bump();
    maybeConnect(entry);
    let released = false;
    return {
      state: readonly(entry.state) as Readonly<ShallowRef<VideoState>>,
      attach(el: HTMLVideoElement): VideoView {
        prepare(el);
        const view: View = { el, shown: ref(false), lastFrameAt: 0, stream: null, stop: null, sample: null };
        // A video that lingered unseen gets its full grace again.
        if (!entry.views.size) entry.lastFrameAt = now();
        entry.views.add(view);
        if (entry.connected && entry.player) bind(entry, view, entry.player.stream);
        return {
          shown: readonly(view.shown),
          detach() {
            view.stop?.();
            view.stop = view.sample = null;
            view.shown.value = false;
            entry.views.delete(view);
          },
        };
      },
      release() {
        if (released) return;
        released = true;
        entry.users--;
        if (entry.users > 0) return;
        bump();
        clearTimeout(entry.lingerTimer);
        entry.lingerTimer = setTimeout(() => destroy(entry), LINGER_MS);
      },
    };
  }

  function offer(camera: number, q: VideoQuality, grant: VideoSource): void {
    const entry = entries.get(keyOf(camera, q));
    if (!entry || entry.users === 0) return;
    entry.grant = grant;
    entry.grantAt = now();
    const patch: Partial<VideoState> = { boxesDrawn: !!grant.boxes_drawn, denied: null };
    if (entry.state.value.phase === "denied") patch.phase = "idle";
    set(entry, patch);
    maybeConnect(entry);
  }

  function deny(camera: number, q: VideoQuality, reason: VideoDenial | string): void {
    const entry = entries.get(keyOf(camera, q));
    if (!entry) return;
    if (entry.state.value.phase === "denied" && entry.state.value.denied === reason) return;
    closePlayer(entry);
    clearTimeout(entry.retryTimer);
    entry.retryTimer = undefined;
    entry.grant = null;
    set(entry, { phase: "denied", denied: reason, stream: null });
  }

  return {
    use,
    offer,
    deny,
    wanted: (camera, q) => {
      const entry = entries.get(keyOf(camera, q));
      return !!entry && isWanted(entry);
    },
    peek: (camera, q) => entries.get(keyOf(camera, q))?.state.value ?? null,
    version: readonly(version),
    get open() {
      return open;
    },
    dispose() {
      for (const entry of [...entries.values()]) destroy(entry);
    },
  };
}

const GESTURES = ["pointerdown", "touchend", "keydown"] as const;

/** What a phone needs to play a video by itself: muted, inline, autoplay (attributes too, for Safari). */
function prepare(el: HTMLVideoElement): void {
  el.muted = true;
  el.defaultMuted = true;
  el.autoplay = true;
  el.playsInline = true;
  el.setAttribute("muted", "");
  el.setAttribute("playsinline", "");
  el.setAttribute("webkit-playsinline", "");
}

/** Calls `onFrame` for each frame the element presents; `sample` is for browsers without
 * requestVideoFrameCallback (their decoded-frame count, read on each check). */
function watchFrames(el: HTMLVideoElement, onFrame: () => void): { stop: () => void; sample: (() => void) | null } {
  if (typeof el.requestVideoFrameCallback === "function") {
    let handle = 0;
    let stopped = false;
    const frame = () => {
      if (stopped) return;
      onFrame();
      handle = el.requestVideoFrameCallback(frame);
    };
    handle = el.requestVideoFrameCallback(frame);
    return {
      stop: () => {
        stopped = true;
        el.cancelVideoFrameCallback?.(handle);
      },
      sample: null,
    };
  }
  let count = 0;
  const sample = () => {
    const quality = el.getVideoPlaybackQuality?.();
    if (!quality) {
      if (!el.paused && el.readyState >= 2) onFrame();
    } else if (quality.totalVideoFrames > count) {
      count = quality.totalVideoFrames;
      onFrame();
    }
  };
  el.addEventListener("playing", onFrame);
  return { stop: () => el.removeEventListener("playing", onFrame), sample };
}

/**
 * The real player, or in fixture mode (dev server only) the drawn pharmacy's video. The guard is
 * written out here, as api.ts does, so a build drops the fixtures' import with its chunk.
 */
function defaultPlayer(url: string, options: PlayerOptions): WhepPlayer {
  if (import.meta.env.DEV && import.meta.env.VITE_VISION_FIXTURES === "1") {
    return lazyPlayer(import("../fixtures/video").then((module) => module.fixtureWhepPlayer(url, options)));
  }
  return createWhepPlayer(url, options);
}

/** A player that comes later (the fixtures' module loads on first use). */
function lazyPlayer(loading: Promise<WhepPlayer>): WhepPlayer {
  let inner: WhepPlayer | null = null;
  let closed = false;
  const ready = loading.then((player) => {
    inner = player;
    if (closed) inner.close();
    return inner;
  });
  return {
    get stream() {
      return inner?.stream as MediaStream;
    },
    async connect(token, signal) {
      const player = await ready;
      return player.connect(token, signal);
    },
    close() {
      closed = true;
      inner?.close();
    },
    get closed() {
      return closed;
    },
  };
}

let shared: VideoPool | null = null;

/** The live view's pool: one for the whole visit, so a video survives going to another page and
 * back within its 10 s. */
export function videoPool(): VideoPool {
  return (shared ??= createVideoPool());
}
