/**
 * The wall's one ask (docs/KOZ.md §13.4a): every picture on screen in one `POST videos/` every 2 s,
 * at most 12 (6 on a phone) and the largest first, its answers handed to the pool; a camera backing
 * off isn't asked for, one beyond the cap is `limited`, a newcomer is asked at once (never more
 * than twice a second), and a server that refuses or lacks the endpoint is left in peace.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { effectScope, ref, type EffectScope } from "vue";

import { json } from "@/test/fixtures";
import { testApp } from "@/test/plugins";

import { createVideoPool, type PlayerOptions, type VideoPool } from "../lib/videoPool";
import { createVideoWall, type TilePlace, type VideoWall } from "../lib/videoWall";
import { WhepError, type WhepPlayer } from "../lib/whep";
import type { VideosAnswer, VideosAsk } from "../types";

let asks: Array<{ at: number; body: VideosAsk }>;
let answer: (body: VideosAsk) => Response | Promise<Response>;
let pool: VideoPool;
let scope: EffectScope;
let wall: VideoWall;
const cap = ref(12);
const enabled = ref(true);
let connects: string[];

/** Players that connect (or refuse, for the cameras in `refuse`). */
let refuse: Set<string>;
function player(url: string, _options: PlayerOptions): WhepPlayer {
  let closed = false;
  return {
    stream: { id: url } as unknown as MediaStream,
    get closed() {
      return closed;
    },
    async connect() {
      connects.push(url);
      if ([...refuse].some((part) => url.includes(part))) throw new WhepError("WHEP answered 503", 503);
    },
    close() {
      closed = true;
    },
  };
}

const link = (camera: number) => ({ whep: `/koz-video/koz/${camera}/sd/whep`, token: `t${camera}`, q: "sd" as const, boxes_drawn: true });
/** Every camera asked for is given. */
const giveAll = (body: VideosAsk): Response => json({ videos: Object.fromEntries((body.sd ?? []).map((id) => [String(id), { sd: link(id) }])), denied: {} } satisfies VideosAnswer);
/** A tile of this size, in grid order. */
const place = (width: number, index = 0): (() => TilePlace) => () => ({ width, height: (width * 9) / 16, top: Math.floor(index / 4) * 200, left: (index % 4) * 300 });

beforeEach(async () => {
  vi.useFakeTimers();
  await testApp("/c/1/vision/live");
  asks = [];
  connects = [];
  refuse = new Set();
  answer = giveAll;
  cap.value = 12;
  enabled.value = true;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init: RequestInit = {}) => {
      if (String(input).endsWith("/vision/videos/")) {
        const body = JSON.parse(String(init.body)) as VideosAsk;
        asks.push({ at: performance.now(), body });
        return answer(body);
      }
      return json({});
    }),
  );
  pool = createVideoPool({ createPlayer: player });
  scope = effectScope();
  wall = scope.run(() => createVideoWall({ enabled, cap, pool }))!;
});
afterEach(() => {
  scope.stop();
  pool.dispose();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

/** A picture on screen: it uses the pool's sd video and registers with the wall, as LiveFrame does. */
function tile(camera: number, where: () => TilePlace) {
  const use = pool.use(camera, "sd");
  const unregister = wall.register(camera, where);
  return {
    use,
    leave() {
      unregister();
      use.release();
    },
  };
}

describe("the wall's video", () => {
  it("asks once for every picture that came on screen together, the largest first, then every 2 s", async () => {
    tile(11, place(300, 0));
    tile(12, place(600, 1));
    tile(13, place(300, 2));
    await vi.advanceTimersByTimeAsync(100);
    expect(asks).toHaveLength(1);
    expect(asks[0]!.body).toEqual({ sd: [12, 11, 13] });
    // The answers went to the pool: each camera connects with its own address.
    expect(connects.sort()).toEqual(["/koz-video/koz/11/sd/whep", "/koz-video/koz/12/sd/whep", "/koz-video/koz/13/sd/whep"]);
    await vi.advanceTimersByTimeAsync(6_000);
    expect(asks.map((ask) => Math.round(ask.at / 100) * 100)).toEqual([0, 2_000, 4_000, 6_000].map((at) => at + Math.round(asks[0]!.at / 100) * 100));
  });

  it("asks for at most 12 (6 on a phone); the others are limited and keep their pictures", async () => {
    for (let n = 0; n < 15; n++) tile(100 + n, place(300 - n, n));
    await vi.advanceTimersByTimeAsync(100);
    expect(asks[0]!.body.sd).toEqual(Array.from({ length: 12 }, (_, n) => 100 + n));
    expect([...wall.limited.value].sort()).toEqual([112, 113, 114]);
    cap.value = 6;
    await vi.advanceTimersByTimeAsync(2_000);
    expect(asks.at(-1)!.body.sd).toHaveLength(6);
    expect(wall.limited.value.size).toBe(9);
  });

  it("asks within a moment for a picture that comes on screen, but never more than twice a second", async () => {
    tile(11, place(300));
    await vi.advanceTimersByTimeAsync(100);
    expect(asks).toHaveLength(1);
    tile(12, place(300, 1));
    await vi.advanceTimersByTimeAsync(100);
    // 100 ms after the first ask: it waits for the half second.
    expect(asks).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(400);
    expect(asks).toHaveLength(2);
    expect(asks[1]!.body.sd).toEqual([11, 12]);
    expect(asks[1]!.at - asks[0]!.at).toBeGreaterThanOrEqual(500);
  });

  it("hands each refusal to the pool, and asks for a camera backing off only once it may try again", async () => {
    refuse.add("/13/");
    answer = () => json({ videos: { "11": { sd: link(11) }, "13": { sd: link(13) } }, denied: { "12": "budget" } } satisfies VideosAnswer);
    tile(11, place(300));
    tile(12, place(300, 1));
    tile(13, place(300, 2));
    await vi.advanceTimersByTimeAsync(100);
    expect(pool.peek(12, "sd")).toMatchObject({ phase: "denied", denied: "budget" });
    // 13's video failed: it backs off 5 s, and isn't asked for meanwhile.
    expect(pool.peek(13, "sd")!.phase).toBe("retrying");
    await vi.advanceTimersByTimeAsync(4_000);
    expect(asks.slice(1).every((ask) => !ask.body.sd!.includes(13))).toBe(true);
    expect(asks.slice(1).every((ask) => ask.body.sd!.includes(12))).toBe(true);
    await vi.advanceTimersByTimeAsync(1_500);
    expect(asks.at(-1)!.body.sd).toContain(13);
  });

  it("asks every 10 s when every camera is refused for a reason that lasts (a 0.3 box, a box offline)", async () => {
    answer = (body) => json({ videos: {}, denied: Object.fromEntries((body.sd ?? []).map((id) => [String(id), "no_video"])) } satisfies VideosAnswer);
    tile(11, place(300));
    tile(12, place(300, 1));
    await vi.advanceTimersByTimeAsync(100);
    expect(pool.peek(11, "sd")).toMatchObject({ phase: "denied", denied: "no_video" });
    await vi.advanceTimersByTimeAsync(9_000);
    expect(asks).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1_500);
    expect(asks).toHaveLength(2);
  });

  it("stops asking when nothing is on screen, when hidden or turned off, and at a 403", async () => {
    const one = tile(11, place(300));
    await vi.advanceTimersByTimeAsync(100);
    one.leave();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(asks).toHaveLength(1);
    tile(12, place(300));
    await vi.advanceTimersByTimeAsync(100);
    expect(asks).toHaveLength(2);
    enabled.value = false;
    await vi.advanceTimersByTimeAsync(10_000);
    expect(asks).toHaveLength(2);
    enabled.value = true;
    await vi.advanceTimersByTimeAsync(600);
    expect(asks).toHaveLength(3);
    answer = () => json({ detail: "No permission." }, 403);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(asks).toHaveLength(4);
  });

  it("asks a server without the endpoint again only every 30 s", async () => {
    answer = () => json({ detail: "Not found." }, 404);
    tile(11, place(300));
    await vi.advanceTimersByTimeAsync(29_000);
    expect(asks).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1_500);
    expect(asks).toHaveLength(2);
  });
});
