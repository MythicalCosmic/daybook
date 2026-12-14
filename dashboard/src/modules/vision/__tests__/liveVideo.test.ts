/**
 * Live video in the live view (docs/KOZ.md §13): the big picture asks `video/?q=hd` every 2 s (every
 * 500 ms for a 0.3 box's boxes), plays it in place of the relay pictures, draws nothing over a video
 * whose boxes are drawn in but the zones, says "Video starting" while it comes, goes back to the
 * pictures without a blank frame, and shows the tile's own sd video at once before changing to hd.
 * A wall tile plays sd from the page's one ask and keeps its pictures, saying why only quietly, when
 * it isn't given.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, ref, type Ref } from "vue";

import { mergeModuleMessages } from "@/i18n";
import { json } from "@/test/fixtures";
import { mountWithProviders, testApp } from "@/test/plugins";

import LiveFrame from "../components/LiveFrame.vue";
import en from "../i18n/en.json";
import { videoPool } from "../lib/videoPool";
import { provideVideoWall } from "../lib/videoWall";
import * as whep from "../lib/whep";
import type { Frame, FramePerson, VideoFeed, VideosAnswer, VideosAsk, Zone } from "../types";

vi.mock("../lib/whep", async (importOriginal) => ({ ...(await importOriginal<typeof import("../lib/whep")>()), createWhepPlayer: vi.fn() }));
const createWhepPlayer = vi.mocked(whep.createWhepPlayer);

const PERSON: FramePerson = { track: 17, box: [0.31, 0.22, 0.12, 0.55], role: "customer", zone: "q1", wait_s: 45 };
const ZONES: Zone[] = [
  { id: "q1", kind: "queue", points: [[0.2, 0.2], [0.6, 0.2], [0.6, 0.95], [0.2, 0.95]] },
  { id: "s1", kind: "staff", points: [[0.65, 0.2], [0.95, 0.2], [0.95, 0.95], [0.65, 0.95]] },
];
const PICTURE = "data:image/jpeg;base64,/9j/4AAQSkZJRg==";
const hd = (extra: Partial<NonNullable<VideoFeed["video"]>> = {}) => ({ whep: "/koz-video/koz/11/whep", token: "t-hd", q: "hd" as const, boxes_drawn: true, ...extra });
const sd = (camera = 11) => ({ whep: `/koz-video/koz/${camera}/sd/whep`, token: "t-sd", q: "sd" as const, boxes_drawn: true });
const feed = (extra: Partial<VideoFeed> = {}): VideoFeed => ({ video: hd(), denied: null, at: null, w: null, h: null, people: [], ...extra });
/** A relay picture (§6.3) with a pharmacist in it. */
const relayFrame = (): Frame => ({ at: new Date().toISOString(), w: 960, h: 540, people: [{ track: 5, box: [0.7, 0.25, 0.1, 0.5], role: "staff", zone: "s1" }], image_b64: "/9j/4AAQSkZJRg==" });

let answerVideo: (q: string) => Response | Promise<Response>;
let answerVideos: (body: VideosAsk) => Response;
let answerFrame: () => Response | Promise<Response>;
let asked: { video: Array<{ at: number; q: string }>; frame: number[]; videos: VideosAsk[]; framesOf: Map<number, number[]> };

interface FakePlayer {
  url: string;
  stream: MediaStream;
  closed: boolean;
  end: (reason: whep.WhepEnd) => void;
}
let players: FakePlayer[];
/** What connecting does: plays, or refuses with a status. */
let relay: (url: string) => "ok" | 404 | 503;

/** Each <video>'s frame callbacks, so a test presents frames on one element only. */
let callbacks: Map<HTMLVideoElement, Map<number, VideoFrameRequestCallback>>;
function present(el: Element | undefined): void {
  const pending = callbacks.get(el as HTMLVideoElement);
  if (!pending) return;
  const list = [...pending.values()];
  pending.clear();
  for (const callback of list) callback(performance.now(), {} as VideoFrameCallbackMetadata);
}

beforeEach(() => {
  vi.useFakeTimers();
  mergeModuleMessages("vision", { en });
  players = [];
  relay = () => "ok";
  asked = { video: [], frame: [], videos: [], framesOf: new Map() };
  answerVideo = () => json(feed());
  answerFrame = () => json(relayFrame());
  answerVideos = (body) => json({ videos: Object.fromEntries((body.sd ?? []).map((id) => [String(id), { sd: sd(id) }])), denied: {} } satisfies VideosAnswer);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init: RequestInit = {}) => {
      const url = new URL(String(input), "http://x");
      if (url.pathname.endsWith("/video/")) {
        asked.video.push({ at: performance.now(), q: url.searchParams.get("q") ?? "" });
        return answerVideo(url.searchParams.get("q") ?? "");
      }
      if (url.pathname.endsWith("/frame/")) {
        asked.frame.push(performance.now());
        const camera = Number(/cameras\/(\d+)\/frame/.exec(url.pathname)?.[1]);
        asked.framesOf.set(camera, [...(asked.framesOf.get(camera) ?? []), performance.now()]);
        return answerFrame();
      }
      if (url.pathname.endsWith("/videos/")) {
        const body = JSON.parse(String(init.body)) as VideosAsk;
        asked.videos.push(body);
        return answerVideos(body);
      }
      return json({});
    }),
  );
  createWhepPlayer.mockImplementation((url, options) => {
    const player: FakePlayer = { url, stream: { id: `stream-${players.length + 1}` } as unknown as MediaStream, closed: false, end: (reason) => options?.onEnd?.(reason) };
    players.push(player);
    return {
      stream: player.stream,
      get closed() {
        return player.closed;
      },
      async connect() {
        await Promise.resolve();
        const result = relay(url);
        if (result !== "ok") throw new whep.WhepError(`WHEP answered ${result}`, result);
      },
      close() {
        player.closed = true;
      },
    };
  });
  callbacks = new Map();
  let next = 0;
  Object.assign(HTMLVideoElement.prototype, {
    requestVideoFrameCallback(this: HTMLVideoElement, callback: VideoFrameRequestCallback) {
      if (!callbacks.has(this)) callbacks.set(this, new Map());
      callbacks.get(this)!.set(++next, callback);
      return next;
    },
    cancelVideoFrameCallback(this: HTMLVideoElement, handle: number) {
      callbacks.get(this)?.delete(handle);
    },
  });
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
});
afterEach(() => {
  videoPool().dispose();
  Reflect.deleteProperty(HTMLVideoElement.prototype, "requestVideoFrameCallback");
  Reflect.deleteProperty(HTMLVideoElement.prototype, "cancelVideoFrameCallback");
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** LiveFrames as the live page holds them: under the page's one ask for the wall's video. */
async function mount(frames: Ref<Array<Record<string, unknown>>>) {
  const app = await testApp("/c/1/vision/live");
  const Page = defineComponent({
    setup() {
      provideVideoWall({ enabled: true, cap: 12 });
      return () => h("div", frames.value.map((props) => h(LiveFrame, { key: `${props.cameraId}-${props.video}`, cameraId: 11, zones: ZONES, ...props })));
    },
  });
  const { wrapper } = mountWithProviders(Page, { plugins: app.plugins });
  await vi.advanceTimersByTimeAsync(0);
  const root = (n = 0) => wrapper.findAll(".koz-frame")[n]!;
  const videoEl = (q: "sd" | "hd", n = 0) => root(n).find(`video[data-live-video="${q}"]`);
  /** Where the drawn people's boxes start (x, in the 1000-wide view box). */
  const boxesAt = (n = 0) => root(n).findAll("svg g[opacity] rect[fill='none']").map((rect) => Number(rect.attributes("x")));
  /** Frames 10 a second on this element for `ms`. */
  const play = async (q: "sd" | "hd", ms: number, n = 0) => {
    for (let t = 0; t < ms; t += 100) {
      present(videoEl(q, n).element);
      await vi.advanceTimersByTimeAsync(100);
    }
  };
  return { wrapper, root, videoEl, boxesAt, play };
}

describe("the camera in focus", () => {
  it("plays hd in place of the pictures, drawing nothing over its drawn-in boxes but the zones", async () => {
    const { wrapper, root, videoEl, boxesAt, play } = await mount(ref([{ video: "hd" }]));
    // Until the video plays: the relay pictures with their boxes, and "Video starting".
    expect(root().find("img").attributes("src")).toBe(PICTURE);
    expect(boxesAt()).toEqual([700]);
    expect(root().attributes("data-video")).toBe("starting");
    expect(root().find("[data-video-starting]").text()).toBe("Video starting");
    expect(asked.video[0]!.q).toBe("hd");
    expect((videoEl("hd").element as HTMLVideoElement).srcObject).toBe(players[0]!.stream);

    await play("hd", 1_000);
    expect(root().attributes("data-video")).toBe("playing");
    expect(root().attributes("data-quality")).toBe("hd");
    expect(root().find("img").exists()).toBe(false);
    // The box drew the people into the video: no boxes, pills or trails of ours, the zones stay.
    expect(boxesAt()).toEqual([]);
    expect(root().findAll(".koz-pill")).toHaveLength(0);
    expect(root().findAll("svg polygon")).toHaveLength(2);
    expect(root().find("[data-video-mark]").text()).toBe("Video");
    expect(root().find("[data-video-starting]").exists()).toBe(false);
    // No more pictures while it plays; the video is asked for every 2 s.
    const pictures = asked.frame.length;
    asked.video = [];
    await play("hd", 4_000);
    expect(asked.frame).toHaveLength(pictures);
    expect(asked.video.length).toBe(2);
    wrapper.unmount();
  });

  it("draws a 0.3 box's boxes over its video, from answers asked every 500 ms", async () => {
    answerVideo = () => json(feed({ video: hd({ boxes_drawn: false }), at: new Date().toISOString(), w: 640, h: 360, people: [PERSON] }));
    const { wrapper, root, boxesAt, play } = await mount(ref([{ video: "hd" }]));
    await play("hd", 1_000);
    expect(root().attributes("data-video")).toBe("playing");
    expect(boxesAt()).toEqual([310]);
    expect(root().find(".koz-pill").text()).toBe("Customer · 0:45");
    asked.video = [];
    await play("hd", 2_000);
    expect(asked.video.length).toBeGreaterThanOrEqual(4);
    answerVideo = () => json(feed({ video: hd({ boxes_drawn: false }), at: new Date().toISOString(), w: 640, h: 360, people: [{ ...PERSON, box: [0.41, 0.22, 0.12, 0.55] }] }));
    await play("hd", 1_500);
    expect(boxesAt()).toEqual([410]);
    wrapper.unmount();
  });

  it("goes back to the pictures when the video fails, without a blank frame, and tries it again after 5 s", async () => {
    const { wrapper, root, videoEl, play } = await mount(ref([{ video: "hd" }]));
    await play("hd", 1_000);
    let first = true;
    answerFrame = () => {
      if (!first) return json(relayFrame());
      first = false;
      return new Response(null, { status: 204 });
    };
    players[0]!.end("failed");
    await vi.advanceTimersByTimeAsync(0);
    // Its last frame stays while the pictures come back; then they fade in over it.
    expect(root().attributes("data-video")).toBeUndefined();
    expect(root().attributes("data-state")).toBe("live");
    expect(videoEl("hd").exists()).toBe(true);
    await vi.advanceTimersByTimeAsync(1_100);
    expect(root().attributes("data-state")).toBe("live");
    expect(root().find("img").attributes("src")).toBe(PICTURE);
    // Not asked for while it waits, so the box stops sending it; then asked and played again.
    const before = asked.video.length;
    await vi.advanceTimersByTimeAsync(3_500);
    expect(asked.video.length).toBe(before);
    await vi.advanceTimersByTimeAsync(1_500);
    expect(asked.video.length).toBeGreaterThan(before);
    expect(players).toHaveLength(2);
    wrapper.unmount();
  });

  it("keeps the pictures and says nothing alarming without a relay, asking only every 15 s", async () => {
    answerVideo = () => json(feed({ video: null, denied: null }));
    const { wrapper, root } = await mount(ref([{ video: "hd" }]));
    await vi.advanceTimersByTimeAsync(14_000);
    expect(asked.video).toHaveLength(1);
    expect(root().attributes("data-video")).toBeUndefined();
    expect(root().attributes("title")).toBeUndefined();
    expect(root().find("img").attributes("src")).toBe(PICTURE);
    expect(createWhepPlayer).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1_500);
    expect(asked.video).toHaveLength(2);
    wrapper.unmount();
  });

  it("shows the tile's sd video at once, then changes to hd once that plays", async () => {
    const frames = ref<Array<Record<string, unknown>>>([{ video: "sd", compact: true }]);
    const { wrapper, root, videoEl, play } = await mount(frames);
    await play("sd", 1_000);
    expect(root().attributes("data-quality")).toBe("sd");
    // Opened in focus: the tile goes, the big picture comes with the same sd video under its hd.
    relay = (url) => (url.endsWith("/11/whep") ? 404 : "ok");
    frames.value = [{ video: "hd" }];
    await vi.advanceTimersByTimeAsync(0);
    expect((videoEl("sd").element as HTMLVideoElement).srcObject).toBe(players[0]!.stream);
    await play("sd", 300);
    expect(root().attributes("data-quality")).toBe("sd");
    expect(root().find("img").exists()).toBe(false);
    // Still one sd session; the hd one is starting (the box hasn't started sending yet).
    expect(players.filter((player) => player.url.endsWith("/sd/whep"))).toHaveLength(1);
    relay = () => "ok";
    await vi.advanceTimersByTimeAsync(1_100);
    expect(players.filter((player) => player.url.endsWith("/11/whep"))).toHaveLength(1);
    // Both play: the hd video shows, the sd one fades away over it.
    present(videoEl("sd").element);
    present(videoEl("hd").element);
    await vi.advanceTimersByTimeAsync(100);
    expect(root().attributes("data-quality")).toBe("hd");
    expect(videoEl("sd").exists()).toBe(true);
    for (let t = 0; t < 500; t += 100) {
      if (videoEl("sd").exists()) present(videoEl("sd").element);
      present(videoEl("hd").element);
      await vi.advanceTimersByTimeAsync(100);
    }
    expect(root().attributes("data-quality")).toBe("hd");
    // The sd video faded away under it and was let go.
    expect(videoEl("sd").exists()).toBe(false);
    wrapper.unmount();
  });
});

describe("a wall tile", () => {
  it("plays its sd video from the wall's ask, and stops asking for pictures", async () => {
    const { wrapper, root, play } = await mount(ref([{ video: "sd", compact: true }]));
    await vi.advanceTimersByTimeAsync(100);
    expect(asked.videos[0]).toEqual({ sd: [11] });
    await play("sd", 600);
    expect(root().attributes("data-video")).toBe("playing");
    expect(root().attributes("data-quality")).toBe("sd");
    const pictures = asked.frame.length;
    await play("sd", 3_000);
    expect(asked.frame).toHaveLength(pictures);
    wrapper.unmount();
  });

  it("keeps its pictures when the video isn't given, saying why only in its tooltip", async () => {
    answerVideos = (body) => json({ videos: {}, denied: Object.fromEntries((body.sd ?? []).map((id) => [String(id), "no_video"])) } satisfies VideosAnswer);
    const { wrapper, root } = await mount(ref([{ video: "sd", compact: true, label: "Kassa 1" }]));
    await vi.advanceTimersByTimeAsync(1_000);
    expect(root().attributes("data-video")).toBeUndefined();
    expect(root().find("img").attributes("src")).toBe(PICTURE);
    expect(root().attributes("data-denied")).toBe("no_video");
    expect(root().attributes("title")).toBe(en["vision.video.why.no_video"]);
    expect(root().attributes("aria-label")).toBe(`Kassa 1. ${en["vision.video.why.no_video"]}`);
    expect(root().find("[data-video-starting]").exists()).toBe(false);
    expect(createWhepPlayer).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("asks a tile's pictures every second beside tiles that play video, every 500 ms on a wall without any", async () => {
    answerVideos = () => json({ videos: { "11": { sd: sd(11) } }, denied: { "12": "budget" } } satisfies VideosAnswer);
    const { wrapper, root, play } = await mount(ref([{ cameraId: 11, video: "sd", compact: true }, { cameraId: 12, video: "sd", compact: true }]));
    await play("sd", 1_000);
    expect(root(0).attributes("data-video")).toBe("playing");
    expect(root(1).attributes("data-denied")).toBe("budget");
    asked.framesOf.set(11, []);
    asked.framesOf.set(12, []);
    await play("sd", 4_000);
    // Tile 12 keeps its pictures, once a second: 25 of those would be too much for the pharmacy.
    expect(asked.framesOf.get(12)!.length).toBeGreaterThanOrEqual(3);
    expect(asked.framesOf.get(12)!.length).toBeLessThanOrEqual(5);
    // Tile 11 plays its video: no pictures at all.
    expect(asked.framesOf.get(11)).toEqual([]);
    wrapper.unmount();

    // A 0.3 box: no tile can play video, the pictures keep their 500 ms.
    answerVideos = (body) => json({ videos: {}, denied: Object.fromEntries((body.sd ?? []).map((id) => [String(id), "no_video"])) } satisfies VideosAnswer);
    const old = await mount(ref([{ cameraId: 11, video: "sd", compact: true }, { cameraId: 12, video: "sd", compact: true }]));
    await vi.advanceTimersByTimeAsync(1_000);
    asked.framesOf.set(12, []);
    await vi.advanceTimersByTimeAsync(4_000);
    expect(asked.framesOf.get(12)!.length).toBeGreaterThanOrEqual(7);
    old.wrapper.unmount();
  });

  it("changes nothing without `video`: pictures only, and no video asked", async () => {
    const { wrapper, root, boxesAt } = await mount(ref([{}]));
    await vi.advanceTimersByTimeAsync(2_000);
    expect(root().find("video").exists()).toBe(false);
    expect(root().find("img").attributes("src")).toBe(PICTURE);
    expect(boxesAt()).toEqual([700]);
    expect(asked.video).toEqual([]);
    expect(asked.videos).toEqual([]);
    wrapper.unmount();
  });
});
