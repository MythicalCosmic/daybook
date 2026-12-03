/**
 * Live video through Daybook (docs/KOZ.md §13.4) in the live view: `useLiveVideo` asks for the
 * video every 500 ms one request at a time, plays the one on offer, tries a failed one again after
 * 5 s, 10, 20 (2 s while the box is only starting to send), and stops when it isn't wanted.
 */
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { defineComponent, ref, type Ref } from "vue";

import { json } from "@/test/fixtures";
import { mountWithProviders, testApp } from "@/test/plugins";

import { useLiveVideo } from "../lib/useLiveVideo";
import * as whep from "../lib/whep";
import type { FramePerson, VideoFeed } from "../types";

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

  it("tries a failed video again after 5 s, then 10, then 20", async () => {
    relay(() => new whep.WhepError("WHEP answered 503", 503));
    const { video, wrapper } = await mountVideo();
    expect(video.status.value).toBe("retrying");
    await vi.advanceTimersByTimeAsync(36_000);
    expect(attempts.at).toEqual([0, 5_000, 15_000, 35_000]);
    // The camera stays watched as video meanwhile, so a try can find it.
    expect(asked.video.length).toBeGreaterThan(70);
    wrapper.unmount();
  });

  it("tries again after 2 s while the box is only starting to send (404)", async () => {
    relay((attempt) => (attempt < 2 ? new whep.WhepError("WHEP answered 404", 404) : null));
    const { video, frame, wrapper } = await mountVideo();
    await vi.advanceTimersByTimeAsync(4_100);
    expect(attempts.at).toEqual([0, 2_000, 4_000]);
    frame();
    expect(video.playing.value).toBe(true);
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

  it("ends the video when the connection fails, and tries again after 5 s", async () => {
    const { video, play, wrapper } = await mountVideo();
    await play(1_000);
    sessions[0]!.end!("failed");
    expect(video.playing.value).toBe(false);
    expect(sessions[0]!.close).toHaveBeenCalledTimes(1);
    expect(video.status.value).toBe("retrying");
    await vi.advanceTimersByTimeAsync(4_400);
    expect(sessions).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(700);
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
