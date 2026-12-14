/**
 * The video pool (docs/KOZ.md §13, "Playing"): one session per camera and quality whatever the
 * number of <video>s, open 10 s after the last view, the relay's 404s asked again every second on
 * the same peer with the latest token for up to 30 s, failures backing off 5, 10, 20 … 60 s, a
 * video whose frames stop going back to pictures, denials closing it, and nothing left open.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createVideoPool, LINGER_MS, type PlayerOptions, type VideoPool } from "../lib/videoPool";
import { WhepError, createWhepPlayer, type WhepPlayer } from "../lib/whep";
import type { VideoSource } from "../types";

/** What the relay does with each connect: connects, refuses with a status, or never answers. */
type Outcome = "ok" | 404 | 401 | 503 | "hang";

interface FakePlayer extends WhepPlayer {
  url: string;
  tokens: string[];
  connects: number[];
  onEnd: PlayerOptions["onEnd"];
  closeCalls: number;
}

let players: FakePlayer[];
let outcome: (player: FakePlayer) => Outcome;
let pool: VideoPool;

function factory(url: string, options: PlayerOptions): WhepPlayer {
  const stream = { id: `stream-${players.length + 1}` } as unknown as MediaStream;
  let closed = false;
  const player: FakePlayer = {
    url,
    tokens: [],
    connects: [],
    onEnd: options.onEnd,
    closeCalls: 0,
    stream,
    get closed() {
      return closed;
    },
    async connect(token: string) {
      player.tokens.push(token);
      player.connects.push(performance.now());
      const result = outcome(player);
      if (result === "hang") return new Promise<void>(() => undefined);
      await Promise.resolve();
      if (result !== "ok") throw new WhepError(`WHEP answered ${result}`, result);
    },
    close() {
      closed = true;
      player.closeCalls++;
    },
  };
  players.push(player);
  return player;
}

const grant = (token = "t1", extra: Partial<VideoSource> = {}): VideoSource => ({ whep: "/koz-video/koz/11/sd/whep", token, q: "sd", boxes_drawn: true, ...extra });

/** A <video> whose frames the test presents (requestVideoFrameCallback), and that "plays". */
function video() {
  const el = document.createElement("video");
  const callbacks = new Map<number, VideoFrameRequestCallback>();
  let next = 0;
  el.requestVideoFrameCallback = (callback) => (callbacks.set(++next, callback), next);
  el.cancelVideoFrameCallback = (handle) => void callbacks.delete(handle);
  el.play = vi.fn(async () => undefined);
  const frame = () => {
    const pending = [...callbacks.values()];
    callbacks.clear();
    for (const callback of pending) callback(performance.now(), {} as VideoFrameCallbackMetadata);
  };
  return { el, frame };
}

/** Frames 10 a second on these elements for `ms`. */
async function frames(ms: number, ...shows: Array<() => void>) {
  for (let t = 0; t < ms; t += 100) {
    for (const show of shows) show();
    await vi.advanceTimersByTimeAsync(100);
  }
}

beforeEach(() => {
  vi.useFakeTimers();
  players = [];
  outcome = () => "ok";
  pool = createVideoPool({ createPlayer: factory });
});
afterEach(() => {
  pool.dispose();
  vi.useRealTimers();
});

describe("the video pool", () => {
  it("plays one session for every view of a camera, its stream on each <video>", async () => {
    const tile = pool.use(11, "sd");
    const focus = pool.use(11, "sd");
    const a = video();
    const b = video();
    const viewA = tile.attach(a.el);
    pool.offer(11, "sd", grant());
    await vi.advanceTimersByTimeAsync(0);
    expect(players).toHaveLength(1);
    expect(tile.state.value.phase).toBe("starting");
    expect(a.el.srcObject).toBe(players[0]!.stream);
    expect(a.el.muted && a.el.playsInline && a.el.autoplay).toBe(true);
    expect(a.el.hasAttribute("playsinline")).toBe(true);
    expect(a.el.play).toHaveBeenCalled();
    a.frame();
    expect(tile.state.value.phase).toBe("playing");
    expect(viewA.shown.value).toBe(true);
    // The focus shows the very same stream, at once: shown once its own element presents a frame.
    const viewB = focus.attach(b.el);
    expect(b.el.srcObject).toBe(players[0]!.stream);
    expect(viewB.shown.value).toBe(false);
    b.frame();
    expect(viewB.shown.value).toBe(true);
    expect(focus.state.value).toBe(tile.state.value);
    expect(players).toHaveLength(1);
    expect(pool.open).toBe(1);
    // Another quality, or another camera, is another session.
    pool.use(11, "hd");
    pool.offer(11, "hd", grant("t9", { whep: "/koz-video/koz/11/whep", q: "hd" }));
    pool.use(12, "sd");
    pool.offer(12, "sd", grant("t9", { whep: "/koz-video/koz/12/sd/whep" }));
    await vi.advanceTimersByTimeAsync(0);
    expect(players.map((player) => player.url)).toEqual(["/koz-video/koz/11/sd/whep", "/koz-video/koz/11/whep", "/koz-video/koz/12/sd/whep"]);
  });

  it("keeps a video open 10 s after its last view, and the next view takes it as it is", async () => {
    const tile = pool.use(11, "sd");
    const a = video();
    tile.attach(a.el).detach();
    pool.offer(11, "sd", grant());
    await vi.advanceTimersByTimeAsync(0);
    tile.release();
    tile.release();
    await vi.advanceTimersByTimeAsync(LINGER_MS - 100);
    expect(players[0]!.closeCalls).toBe(0);
    // Back from the camera in focus: the same video, no new session.
    const again = pool.use(11, "sd");
    const b = video();
    again.attach(b.el);
    expect(b.el.srcObject).toBe(players[0]!.stream);
    await frames(LINGER_MS, b.frame);
    expect(players).toHaveLength(1);
    expect(players[0]!.closeCalls).toBe(0);
    again.release();
    await vi.advanceTimersByTimeAsync(LINGER_MS);
    expect(players[0]!.closeCalls).toBe(1);
    expect(pool.open).toBe(0);
    expect(pool.peek(11, "sd")).toBeNull();
    // Used after that: a new session.
    pool.use(11, "sd");
    pool.offer(11, "sd", grant("t2"));
    await vi.advanceTimersByTimeAsync(0);
    expect(players).toHaveLength(2);
  });

  it("doesn't judge a video nobody shows while it lingers, and gives it its grace back", async () => {
    const tile = pool.use(11, "sd");
    const a = video();
    const view = tile.attach(a.el);
    pool.offer(11, "sd", grant());
    await frames(1_000, a.frame);
    view.detach();
    tile.release();
    await vi.advanceTimersByTimeAsync(8_000);
    expect(pool.peek(11, "sd")!.phase).toBe("playing");
    const back = pool.use(11, "sd");
    const b = video();
    back.attach(b.el);
    await vi.advanceTimersByTimeAsync(1_000);
    b.frame();
    expect(players[0]!.closeCalls).toBe(0);
  });

  it("asks the relay again every second while the box hasn't started sending, on one peer, with the latest token", async () => {
    outcome = (player) => (player.connects.length < 4 ? 404 : "ok");
    const tile = pool.use(11, "sd");
    const a = video();
    tile.attach(a.el);
    pool.offer(11, "sd", grant("t1"));
    await vi.advanceTimersByTimeAsync(1_500);
    // The wall asks every 2 s: each answer has a fresh token.
    pool.offer(11, "sd", grant("t2"));
    await vi.advanceTimersByTimeAsync(1_000);
    pool.offer(11, "sd", grant("t3"));
    await vi.advanceTimersByTimeAsync(1_000);
    expect(players).toHaveLength(1);
    expect(players[0]!.connects).toEqual([0, 1_000, 2_000, 3_000]);
    expect(players[0]!.tokens).toEqual(["t1", "t1", "t2", "t3"]);
    // "Video starting" all along, and asked for all along (asking is what starts the box).
    expect(tile.state.value.phase).toBe("starting");
    expect(pool.wanted(11, "sd")).toBe(true);
    a.frame();
    expect(tile.state.value.phase).toBe("playing");
  });

  it("gives the box 30 s to start, then backs off like any failure", async () => {
    outcome = () => 404;
    const tile = pool.use(11, "sd");
    const versions: number[] = [];
    for (let t = 0; t <= 31_000; t += 1_000) {
      pool.offer(11, "sd", grant(`t${t}`));
      await vi.advanceTimersByTimeAsync(1_000);
      versions.push(pool.version.value);
    }
    const connects = players[0]!.connects;
    expect(connects[0]).toBe(0);
    expect(connects.at(-1)).toBe(30_000);
    expect(connects).toHaveLength(31);
    expect(tile.state.value.phase).toBe("retrying");
    // Not asked for while it waits: the box stops sending what nobody can see.
    expect(pool.wanted(11, "sd")).toBe(false);
    expect(players[0]!.closeCalls).toBe(1);
  });

  it("tries a failed video again after 5 s, 10, 20, 40, then every 60, each start on a fresh answer", async () => {
    outcome = () => 503;
    const tile = pool.use(11, "sd");
    const starts: number[] = [];
    pool.offer(11, "sd", grant());
    // An asker that asks whenever the pool wants it (as the wall does), every 2 s.
    const asker = setInterval(() => {
      if (pool.wanted(11, "sd")) pool.offer(11, "sd", grant(`t${performance.now()}`));
    }, 2_000);
    await vi.advanceTimersByTimeAsync(260_000);
    clearInterval(asker);
    for (const player of players) starts.push(...player.connects);
    // 0; +5 s (and the next ask, ≤ 2 s later); +10; +20; +40; then every 60.
    const gaps = starts.slice(1).map((at, i) => at - starts[i]!);
    expect(gaps.map((gap) => Math.round(gap / 1000))).toEqual([6, 10, 20, 40, 60, 60, 60]);
    expect(tile.state.value.phase).toBe("retrying");
    // Each try a new peer; every one closed.
    expect(players.every((player) => player.closeCalls === 1)).toBe(true);
    expect(pool.open).toBe(0);
  });

  it("starts the backoff again from 5 s after a video that played 30 s", async () => {
    const tile = pool.use(11, "sd");
    const a = video();
    tile.attach(a.el);
    pool.offer(11, "sd", grant());
    await frames(500, a.frame);
    players[0]!.onEnd("failed");
    expect(tile.state.value.phase).toBe("retrying");
    await vi.advanceTimersByTimeAsync(5_000);
    pool.offer(11, "sd", grant("t2"));
    await frames(31_000, a.frame);
    players[1]!.onEnd("failed");
    await vi.advanceTimersByTimeAsync(4_900);
    expect(tile.state.value.phase).toBe("retrying");
    await vi.advanceTimersByTimeAsync(200);
    expect(tile.state.value.phase).toBe("idle");
  });

  it("lets the pictures back after 2 s without a frame, and ends the video after 5", async () => {
    const tile = pool.use(11, "sd");
    const a = video();
    const view = tile.attach(a.el);
    pool.offer(11, "sd", grant());
    await frames(1_000, a.frame);
    expect(view.shown.value).toBe(true);
    await vi.advanceTimersByTimeAsync(2_100);
    expect(view.shown.value).toBe(false);
    expect(tile.state.value.phase).toBe("stalled");
    await frames(300, a.frame);
    expect(view.shown.value).toBe(true);
    expect(tile.state.value.phase).toBe("playing");
    await vi.advanceTimersByTimeAsync(5_100);
    expect(tile.state.value.phase).toBe("retrying");
    expect(tile.state.value.stream).toBeNull();
    expect(players[0]!.closeCalls).toBe(1);
  });

  it("waits 8 s for the first frame of a new video", async () => {
    const tile = pool.use(11, "sd");
    const a = video();
    tile.attach(a.el);
    pool.offer(11, "sd", grant());
    await vi.advanceTimersByTimeAsync(7_900);
    expect(tile.state.value.phase).toBe("starting");
    await vi.advanceTimersByTimeAsync(700);
    expect(tile.state.value.phase).toBe("retrying");
  });

  it("closes a video Daybook denies, says why, and plays it again when it is given", async () => {
    const tile = pool.use(11, "sd");
    const a = video();
    tile.attach(a.el);
    pool.offer(11, "sd", grant());
    await frames(500, a.frame);
    pool.deny(11, "sd", "budget");
    expect(tile.state.value).toMatchObject({ phase: "denied", denied: "budget", stream: null });
    expect(players[0]!.closeCalls).toBe(1);
    // Still asked for: the budget may free up.
    expect(pool.wanted(11, "sd")).toBe(true);
    pool.offer(11, "sd", grant("t2"));
    await vi.advanceTimersByTimeAsync(0);
    expect(tile.state.value.denied).toBeNull();
    expect(players).toHaveLength(2);
    a.frame();
    expect(tile.state.value.phase).toBe("playing");
  });

  it("never starts on an answer nobody needs or one too old", async () => {
    pool.offer(11, "sd", grant());
    expect(pool.peek(11, "sd")).toBeNull();
    outcome = () => 503;
    const tile = pool.use(11, "sd");
    pool.offer(11, "sd", grant());
    await vi.advanceTimersByTimeAsync(0);
    expect(players).toHaveLength(1);
    // After its backoff the old answer isn't used: the next ask brings a fresh token.
    await vi.advanceTimersByTimeAsync(30_000);
    expect(players).toHaveLength(1);
    expect(tile.state.value.phase).toBe("idle");
    expect(pool.wanted(11, "sd")).toBe(true);
  });

  it("tells the askers when something starts or stops being wanted", async () => {
    const before = pool.version.value;
    const tile = pool.use(11, "sd");
    expect(pool.version.value).toBeGreaterThan(before);
    const second = pool.use(11, "sd");
    const mid = pool.version.value;
    second.release();
    expect(pool.version.value).toBe(mid);
    tile.release();
    expect(pool.version.value).toBeGreaterThan(mid);
    expect(pool.wanted(11, "sd")).toBe(false);
  });

  it("waits for a tap when the browser refuses to play (an iPhone in Low Power Mode)", async () => {
    const tile = pool.use(11, "sd");
    const a = video();
    a.el.play = vi.fn(() => Promise.reject(Object.assign(new Error("refused"), { name: "NotAllowedError" })));
    tile.attach(a.el);
    pool.offer(11, "sd", grant());
    await vi.advanceTimersByTimeAsync(20_000);
    // Not taken for broken: the session waits.
    expect(players[0]!.closeCalls).toBe(0);
    expect(tile.state.value.phase).toBe("starting");
    a.el.play = vi.fn(async () => undefined);
    document.dispatchEvent(new Event("pointerdown"));
    expect(a.el.play).toHaveBeenCalledTimes(1);
    a.frame();
    expect(tile.state.value.phase).toBe("playing");
  });

  it("leaves no session open: lingering, failing, denied, let go mid-connect, or disposed", async () => {
    outcome = (player) => (player.url.includes("/13/") ? "hang" : player.url.includes("/12/") ? 503 : "ok");
    const uses = [11, 12, 13, 14].map((camera) => pool.use(camera, "sd"));
    for (const camera of [11, 12, 13, 14]) pool.offer(camera, "sd", grant(`t${camera}`, { whep: `/koz-video/koz/${camera}/sd/whep` }));
    await vi.advanceTimersByTimeAsync(0);
    pool.deny(14, "sd", "offline");
    for (const use of uses) use.release();
    await vi.advanceTimersByTimeAsync(LINGER_MS + 100);
    expect(pool.open).toBe(0);
    expect(players.every((player) => player.closeCalls === 1)).toBe(true);
    // And dispose closes what is still playing.
    pool.use(15, "sd");
    pool.offer(15, "sd", grant("t15", { whep: "/koz-video/koz/15/sd/whep" }));
    await vi.advanceTimersByTimeAsync(0);
    expect(pool.open).toBe(1);
    pool.dispose();
    expect(pool.open).toBe(0);
    expect(players.at(-1)!.closeCalls).toBe(1);
  });
});

describe("the pool with the WHEP player", () => {
  /** A peer that connects; counts what was made and what was closed. */
  let made: number;
  let closed: number;
  class Peer extends EventTarget {
    connectionState: RTCPeerConnectionState = "new";
    iceGatheringState: RTCIceGatheringState = "complete";
    localDescription = { type: "offer", sdp: "v=0\r\n" };
    constructor() {
      super();
      made++;
    }
    addTransceiver() {
      return { receiver: { track: new EventTarget() } };
    }
    async createOffer() {
      return { type: "offer", sdp: "v=0\r\n" };
    }
    async setLocalDescription() {}
    async setRemoteDescription() {
      setTimeout(() => {
        this.connectionState = "connected";
        this.dispatchEvent(new Event("connectionstatechange"));
      }, 10);
    }
    close() {
      closed++;
      this.connectionState = "closed";
    }
  }

  beforeEach(() => {
    made = closed = 0;
    vi.stubGlobal("RTCPeerConnection", Peer);
    vi.stubGlobal("MediaStream", class {});
  });
  afterEach(() => vi.unstubAllGlobals());

  it("closes every peer connection it made, whatever happened", async () => {
    let answers = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: URL, init: RequestInit) => {
        if (init.method === "DELETE") return { status: 200 } as Response;
        answers++;
        // Two 404s (the box starting), then the relay plays.
        const status = answers <= 2 ? 404 : 201;
        return { status, headers: new Headers(status === 201 ? { Location: "/koz/11/sd/whep/1" } : {}), text: async () => "v=0\r\n" } as unknown as Response;
      }),
    );
    const real = createVideoPool({ createPlayer: (url, options) => createWhepPlayer(url, options) });
    const tile = real.use(11, "sd");
    for (let t = 0; t < 4; t++) {
      real.offer(11, "sd", grant(`t${t}`));
      await vi.advanceTimersByTimeAsync(1_000);
    }
    // The box's start-up cost one peer, not three.
    expect(made).toBe(1);
    expect(real.open).toBe(1);
    tile.release();
    await vi.advanceTimersByTimeAsync(LINGER_MS + 100);
    expect(closed).toBe(made);
    expect(real.open).toBe(0);
    real.dispose();
  });
});
