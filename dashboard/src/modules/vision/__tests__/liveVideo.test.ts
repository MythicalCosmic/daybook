/**
 * Live video through Daybook (docs/KOZ.md §13.4) in the live view: `useLiveVideo` asks for the
 * video every 500 ms one request at a time, plays the one on offer, tries a failed one again after
 * 5 s, 10, 20 (every second while the box is only starting to send), and stops when it isn't
 * wanted. The big picture (LiveFrame `video`) shows it in place of the relay pictures with the
 * boxes from its meta, and goes back to the pictures without a blank frame; without `video`
 * nothing changes.
 */
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { defineComponent, ref, type Ref } from "vue";

import { mergeModuleMessages } from "@/i18n";
import { json } from "@/test/fixtures";
import { mountWithProviders, testApp } from "@/test/plugins";

import LiveFrame from "../components/LiveFrame.vue";
import en from "../i18n/en.json";
import { useLiveVideo } from "../lib/useLiveVideo";
import * as whep from "../lib/whep";
import type { Frame, FramePerson, VideoFeed, Zone } from "../types";

vi.mock("../lib/whep", async (importOriginal) => ({ ...(await importOriginal<typeof import("../lib/whep")>()), playWhep: vi.fn() }));
const playWhep = vi.mocked(whep.playWhep);

const PERSON: FramePerson = { track: 17, box: [0.31, 0.22, 0.12, 0.55], role: "customer", zone: "q1", wait_s: 45 };
const OFFER = { whep: "/koz-video/koz/11/whep", token: "t1" };
const feed = (extra: Partial<VideoFeed> = {}): VideoFeed => ({ video: OFFER, at: "2026-12-03T09:12:01.250Z", w: 640, h: 360, people: [PERSON], ...extra });

/** What the API answers (`video/` and `frame/`), and when each was asked (fake ms). */
let answerVideo: () => Response | Promise<Response>;
let answerFrame: () => Response | Promise<Response>;
let asked: { video: number[]; frame: number[] };

interface FakeSession {
  stream: MediaStream;
  close: Mock;
  end: ((reason: whep.WhepEnd) => void) | undefined;
  at: number;
}
let sessions: FakeSession[];

/** The video's sessions: each connects, unless `refuse` says how it fails. */
function relay(refuse: (attempt: number) => Error | null = () => null) {
  playWhep.mockImplementation(async (_url, _token, options) => {
    const error = refuse(sessions.length + attempts.failed);
    if (error) {
      attempts.failed++;
      attempts.at.push(performance.now());
      throw error;
    }
    attempts.at.push(performance.now());
    const session: FakeSession = { stream: { id: `stream-${sessions.length + 1}` } as unknown as MediaStream, close: vi.fn(), end: options?.onEnd, at: performance.now() };
    sessions.push(session);
    return session;
  });
}
let attempts: { failed: number; at: number[] };

beforeEach(() => {
  vi.useFakeTimers();
  sessions = [];
  attempts = { failed: 0, at: [] };
  asked = { video: [], frame: [] };
  answerVideo = () => json(feed());
  answerFrame = () => new Response(null, { status: 204 });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      const url = String(input);
      if (url.endsWith("/video/")) {
        asked.video.push(performance.now());
        return answerVideo();
      }
      if (url.endsWith("/frame/")) {
        asked.frame.push(performance.now());
        return answerFrame();
      }
      return json({});
    }),
  );
  relay();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

/** A <video> whose frames the test shows (requestVideoFrameCallback), and that "plays". */
function fakeVideo() {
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

async function mountVideo(enabled: Ref<boolean> = ref(true)) {
  const app = await testApp("/c/1/vision/live");
  const { el, frame } = fakeVideo();
  let video!: ReturnType<typeof useLiveVideo>;
  const Probe = defineComponent({
    setup() {
      video = useLiveVideo(11, { enabled, element: el });
      return () => null;
    },
  });
  const { wrapper } = mountWithProviders(Probe, { plugins: app.plugins });
  await vi.advanceTimersByTimeAsync(0);
  /** Frames 10 a second for `ms`. */
  const play = async (ms: number) => {
    for (let t = 0; t < ms; t += 100) {
      frame();
      await vi.advanceTimersByTimeAsync(100);
    }
  };
  return { video, el, frame, play, wrapper, enabled };
}

describe("the live video", () => {
  it("plays the video on offer, once its frames show, with the latest boxes", async () => {
    const { video, el, frame, wrapper } = await mountVideo();
    expect(playWhep).toHaveBeenCalledTimes(1);
    expect(playWhep.mock.calls[0]!.slice(0, 2)).toEqual(["/koz-video/koz/11/whep", "t1"]);
    expect(video.status.value).toBe("connecting");
    expect(video.stream.value).toBe(sessions[0]!.stream);
    expect(el.srcObject).toBe(sessions[0]!.stream);
    expect(el.muted).toBe(true);
    expect(video.playing.value).toBe(false);
    frame();
    expect(video.playing.value).toBe(true);
    expect(video.status.value).toBe("playing");
    expect(video.meta.value).toEqual({ at: "2026-12-03T09:12:01.250Z", w: 640, h: 360, people: [PERSON] });
    expect(video.receivedAt.value).toBeGreaterThan(0);
    wrapper.unmount();
  });

  it("asks every 500 ms, one request at a time", async () => {
    const { play, wrapper } = await mountVideo();
    await play(2_000);
    expect(asked.video).toEqual([0, 500, 1_000, 1_500, 2_000]);
    // A slow answer: the next question waits for it.
    answerVideo = () => new Promise((resolve) => setTimeout(() => resolve(json(feed())), 1_200));
    asked.video = [];
    await play(3_000);
    expect(asked.video).toHaveLength(3);
    expect(asked.video[0]).toBe(2_500);
    for (let i = 1; i < asked.video.length; i++) expect(asked.video[i]! - asked.video[i - 1]!).toBeGreaterThanOrEqual(1_200);
    // One video all along.
    expect(playWhep).toHaveBeenCalledTimes(1);
    wrapper.unmount();
  });

  it("asks only every 15 s while there is no video on offer, and the pictures stay the relay's", async () => {
    answerVideo = () => json(feed({ video: null, at: null, w: null, h: null, people: [] }));
    const { video, wrapper } = await mountVideo();
    expect(video.status.value).toBe("unavailable");
    await vi.advanceTimersByTimeAsync(14_900);
    expect(asked.video).toEqual([0]);
    await vi.advanceTimersByTimeAsync(200);
    expect(asked.video).toEqual([0, 15_000]);
    expect(playWhep).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("tries a failed video again after 5 s, then 10, then 20, asking nothing while it waits", async () => {
    relay(() => new whep.WhepError("WHEP answered 503", 503));
    const { video, wrapper } = await mountVideo();
    expect(video.status.value).toBe("retrying");
    await vi.advanceTimersByTimeAsync(36_000);
    expect(attempts.at).toEqual([0, 5_000, 15_000, 35_000]);
    // Not asked in between, so the box stops sending a video nobody sees; asking again starts it.
    expect(asked.video).toEqual([0, 5_000, 15_000, 35_000]);
    wrapper.unmount();
  });

  it("tries again every second while the box is only starting to send (404), asking all along", async () => {
    relay((attempt) => (attempt < 3 ? new whep.WhepError("WHEP answered 404", 404) : null));
    const { video, frame, wrapper } = await mountVideo();
    await vi.advanceTimersByTimeAsync(3_100);
    expect(attempts.at).toEqual([0, 1_000, 2_000, 3_000]);
    // Asking is what starts the box.
    expect(asked.video).toEqual([0, 500, 1_000, 1_500, 2_000, 2_500, 3_000]);
    frame();
    expect(video.playing.value).toBe(true);
    wrapper.unmount();
  });

  it("backs off from a 404 that lasts past ~15 s, then gives the box its 15 s again", async () => {
    relay(() => new whep.WhepError("WHEP answered 404", 404));
    const { wrapper } = await mountVideo();
    await vi.advanceTimersByTimeAsync(36_000);
    const seconds = (from: number) => Array.from({ length: 16 }, (_, i) => from + i * 1_000);
    // Every second for 15 s, a 5 s wait, then every second again (the box was asked anew).
    expect(attempts.at).toEqual([...seconds(0), ...seconds(20_000)]);
    // Nothing asked in the waits (the next one is 10 s, from 35 s).
    expect(asked.video.filter((at) => (at > 15_000 && at < 20_000) || at > 35_000)).toEqual([]);
    wrapper.unmount();
  });

  it("lets the pictures come back after 2 s without a frame, and ends the video after 5", async () => {
    const { video, play, wrapper } = await mountVideo();
    await play(1_000);
    expect(video.playing.value).toBe(true);
    await vi.advanceTimersByTimeAsync(1_900);
    expect(video.playing.value).toBe(true);
    await vi.advanceTimersByTimeAsync(700);
    expect(video.playing.value).toBe(false);
    expect(video.status.value).toBe("stalled");
    expect(sessions[0]!.close).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(3_000);
    expect(sessions[0]!.close).toHaveBeenCalledTimes(1);
    expect(video.status.value).toBe("retrying");
    expect(video.stream.value).toBeNull();
    await vi.advanceTimersByTimeAsync(5_500);
    expect(sessions).toHaveLength(2);
    wrapper.unmount();
  });

  it("goes on when the frames come back in time", async () => {
    const { video, play, wrapper } = await mountVideo();
    await play(500);
    await vi.advanceTimersByTimeAsync(3_000);
    expect(video.playing.value).toBe(false);
    await play(500);
    expect(video.playing.value).toBe(true);
    expect(video.status.value).toBe("playing");
    expect(sessions[0]!.close).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("ends the video when the connection fails, and asks for it again only after 5 s", async () => {
    const { video, play, wrapper } = await mountVideo();
    await play(1_000);
    sessions[0]!.end!("failed");
    expect(video.playing.value).toBe(false);
    expect(sessions[0]!.close).toHaveBeenCalledTimes(1);
    expect(video.status.value).toBe("retrying");
    await vi.advanceTimersByTimeAsync(4_400);
    expect(sessions).toHaveLength(1);
    expect(asked.video.filter((at) => at > 1_000)).toEqual([]);
    await vi.advanceTimersByTimeAsync(700);
    expect(asked.video.filter((at) => at > 1_000)).toEqual([6_000]);
    expect(sessions).toHaveLength(2);
    wrapper.unmount();
  });

  it("keeps a video that plays when an answer offers none", async () => {
    const { video, play, wrapper } = await mountVideo();
    await play(500);
    answerVideo = () => json(feed({ video: null }));
    await play(2_000);
    expect(video.playing.value).toBe(true);
    expect(sessions[0]!.close).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("stops asking and closes the video when it isn't wanted, and when it goes", async () => {
    const { video, play, wrapper, enabled } = await mountVideo();
    await play(1_000);
    enabled.value = false;
    await vi.advanceTimersByTimeAsync(0);
    expect(sessions[0]!.close).toHaveBeenCalledTimes(1);
    expect(video.playing.value).toBe(false);
    expect(video.status.value).toBe("idle");
    const before = asked.video.length;
    await vi.advanceTimersByTimeAsync(5_000);
    expect(asked.video).toHaveLength(before);
    // Wanted again: at once, from the start.
    enabled.value = true;
    await vi.advanceTimersByTimeAsync(0);
    expect(asked.video).toHaveLength(before + 1);
    expect(sessions).toHaveLength(2);
    wrapper.unmount();
    expect(sessions[1]!.close).toHaveBeenCalledTimes(1);
    const after = asked.video.length;
    await vi.advanceTimersByTimeAsync(5_000);
    expect(asked.video).toHaveLength(after);
  });

  it("stops at a 403, as the pictures do", async () => {
    answerVideo = () => json({ detail: "No permission." }, 403);
    const { video, wrapper } = await mountVideo();
    expect(video.status.value).toBe("denied");
    await vi.advanceTimersByTimeAsync(5_000);
    expect(asked.video).toEqual([0]);
    expect(playWhep).not.toHaveBeenCalled();
    wrapper.unmount();
  });
});

describe("the big picture with video", () => {
  const ZONES: Zone[] = [
    { id: "q1", kind: "queue", points: [[0.2, 0.2], [0.6, 0.2], [0.6, 0.95], [0.2, 0.95]] },
    { id: "s1", kind: "staff", points: [[0.65, 0.2], [0.95, 0.2], [0.95, 0.95], [0.65, 0.95]] },
  ];
  const PICTURE = "data:image/jpeg;base64,/9j/4AAQSkZJRg==";
  /** A relay picture (§6.3) with someone else in it than the video's meta: the pharmacist. */
  const relayFrame = (): Frame => ({
    at: new Date().toISOString(),
    w: 960,
    h: 540,
    people: [{ track: 5, box: [0.7, 0.25, 0.1, 0.5], role: "staff", zone: "s1" }],
    image_b64: "/9j/4AAQSkZJRg==",
  });

  let callbacks: Map<number, VideoFrameRequestCallback>;
  /** The <video> shows a frame. */
  const showFrame = () => {
    const pending = [...callbacks.values()];
    callbacks.clear();
    for (const callback of pending) callback(performance.now(), {} as VideoFrameCallbackMetadata);
  };
  /** The video plays 10 frames a second for `ms`. */
  const playFor = async (ms: number) => {
    for (let t = 0; t < ms; t += 100) {
      showFrame();
      await vi.advanceTimersByTimeAsync(100);
    }
  };

  beforeEach(() => {
    mergeModuleMessages("vision", { en });
    answerFrame = () => json(relayFrame());
    callbacks = new Map();
    let next = 0;
    Object.assign(HTMLVideoElement.prototype, {
      requestVideoFrameCallback: (callback: VideoFrameRequestCallback) => (callbacks.set(++next, callback), next),
      cancelVideoFrameCallback: (handle: number) => void callbacks.delete(handle),
    });
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
  });
  afterEach(() => {
    Reflect.deleteProperty(HTMLVideoElement.prototype, "requestVideoFrameCallback");
    Reflect.deleteProperty(HTMLVideoElement.prototype, "cancelVideoFrameCallback");
  });

  async function mountFrame(props: Record<string, unknown> = {}) {
    const app = await testApp("/c/1/vision/live");
    const { wrapper } = mountWithProviders(LiveFrame, { props: { cameraId: 11, zones: ZONES, ...props }, plugins: app.plugins });
    await vi.advanceTimersByTimeAsync(0);
    const root = () => wrapper.find(".koz-frame");
    /** Where the drawn people's boxes start (x, in the 1000-wide view box). */
    const boxesAt = () => wrapper.findAll("svg g[opacity] rect[fill='none']").map((rect) => Number(rect.attributes("x")));
    return { wrapper, root, boxesAt };
  }

  it("plays the video in place of the pictures, with the boxes from its meta, and stops asking for pictures", async () => {
    const { wrapper, root, boxesAt } = await mountFrame({ video: true });
    // Until the video plays: the relay pictures, as before.
    expect(wrapper.find("img").attributes("src")).toBe(PICTURE);
    expect(root().attributes("data-video")).toBeUndefined();
    expect(wrapper.find("video[data-live-video]").exists()).toBe(true);
    expect((wrapper.find("video").element as HTMLVideoElement).srcObject).toBe(sessions[0]!.stream);

    await playFor(1_000);
    expect(root().attributes("data-video")).toBe("playing");
    expect(root().attributes("data-state")).toBe("live");
    expect(wrapper.find("img").exists()).toBe(false);
    // The customer of the video's meta (x 0.31); the relay's pharmacist has gone.
    expect(boxesAt()).toEqual([310]);
    expect(wrapper.find(".koz-pill").text()).toBe("Customer · 0:45");
    expect(wrapper.find("[data-video-mark]").text()).toBe("Video");

    const pictures = asked.frame.length;
    await playFor(3_000);
    expect(asked.frame).toHaveLength(pictures);
    // The meta moves, and so do the boxes.
    answerVideo = () => json(feed({ at: "2026-12-03T09:12:05.000Z", people: [{ ...PERSON, box: [0.41, 0.22, 0.12, 0.55] }] }));
    await playFor(1_500);
    expect(boxesAt()).toEqual([410]);
    wrapper.unmount();
  });

  it("changes nothing without `video`: pictures only, and no video asked", async () => {
    const { wrapper, root, boxesAt } = await mountFrame();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(wrapper.find("video").exists()).toBe(false);
    expect(wrapper.find("[data-video-mark]").exists()).toBe(false);
    expect(root().attributes("data-video")).toBeUndefined();
    expect(wrapper.find("img").attributes("src")).toBe(PICTURE);
    expect(boxesAt()).toEqual([700]);
    expect(asked.video).toEqual([]);
    expect(asked.frame.length).toBeGreaterThanOrEqual(4);
    expect(playWhep).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("goes back to the pictures when the video fails, without a blank frame", async () => {
    const { wrapper, root, boxesAt } = await mountFrame({ video: true });
    await playFor(1_000);
    expect(root().attributes("data-video")).toBe("playing");
    // The box sends pictures again only once it hears of the watch: a 204 first.
    let first = true;
    answerFrame = () => {
      if (!first) return json(relayFrame());
      first = false;
      return new Response(null, { status: 204 });
    };
    const pictures = asked.frame.length;
    sessions[0]!.end!("failed");
    await vi.advanceTimersByTimeAsync(0);
    // The video's last frame stays, with its boxes, while the pictures come back.
    expect(root().attributes("data-video")).toBeUndefined();
    expect(root().attributes("data-state")).toBe("live");
    expect(wrapper.find("video").exists()).toBe(true);
    expect(boxesAt()).toEqual([310]);
    await vi.advanceTimersByTimeAsync(100);
    expect(asked.frame.length).toBe(pictures + 1);
    expect(root().attributes("data-state")).toBe("live");
    await vi.advanceTimersByTimeAsync(1_000);
    expect(asked.frame.length).toBeGreaterThan(pictures + 1);
    expect(root().attributes("data-state")).toBe("live");
    expect(wrapper.find("img").attributes("src")).toBe(PICTURE);
    expect(boxesAt()).toEqual([700]);
    // And the video is tried again after 5 s.
    await vi.advanceTimersByTimeAsync(4_500);
    expect(sessions).toHaveLength(2);
    wrapper.unmount();
  });

  it("shows nothing rather than a frozen video when no picture comes back within 4 s", async () => {
    const { wrapper, root } = await mountFrame({ video: true });
    await playFor(1_000);
    answerFrame = () => new Response(null, { status: 204 });
    sessions[0]!.end!("failed");
    await vi.advanceTimersByTimeAsync(3_800);
    expect(root().attributes("data-state")).toBe("live");
    await vi.advanceTimersByTimeAsync(400);
    expect(root().attributes("data-state")).toBe("waiting");
    wrapper.unmount();
  });
});
