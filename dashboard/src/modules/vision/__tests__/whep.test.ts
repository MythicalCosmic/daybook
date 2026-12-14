/**
 * The WHEP player (docs/KOZ.md §13.4) against a fake peer and a fake relay: the offer goes with its
 * candidates and the token, the answer is set, the session's Location (relative, and under the
 * `/koz-video/` prefix) gets the DELETE on close, and a refused offer, a peer that never connects
 * or fails, and the video's own end are each reported once.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { WhepError, createWhepPlayer, playWhep, sessionUrl, type WhepEnd } from "../lib/whep";

type Outcome = "connected" | "failed" | "never";

class FakeTrack extends EventTarget {
  readonly kind = "video";
}

class FakeStream {
  constructor(readonly tracks: FakeTrack[]) {}
}

let peers: FakePeer[] = [];
/** What the next peer does once the answer is set. */
let outcome: Outcome = "connected";
/** When the next peer has gathered its candidates (ms after the offer), or never. */
let gatherAfter: number | null = 5;

class FakePeer extends EventTarget {
  connectionState: RTCPeerConnectionState = "new";
  iceGatheringState: RTCIceGatheringState = "new";
  localDescription: { type: string; sdp: string } | null = null;
  remoteDescription: RTCSessionDescriptionInit | null = null;
  transceivers: Array<{ kind: string; init: RTCRtpTransceiverInit }> = [];
  readonly track = new FakeTrack();
  closed = false;

  constructor() {
    super();
    peers.push(this);
  }

  addTransceiver(kind: string, init: RTCRtpTransceiverInit) {
    this.transceivers.push({ kind, init });
    return { receiver: { track: this.track } };
  }

  async createOffer() {
    return { type: "offer", sdp: "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\na=recvonly\r\n" };
  }

  async setLocalDescription(description: { type: string; sdp: string }) {
    this.localDescription = { ...description };
    this.iceGatheringState = "gathering";
    if (gatherAfter !== null)
      setTimeout(() => {
        this.localDescription!.sdp += "a=candidate:1 1 udp 2122260223 192.168.1.5 50000 typ host\r\n";
        this.iceGatheringState = "complete";
        this.dispatchEvent(new Event("icegatheringstatechange"));
      }, gatherAfter);
  }

  async setRemoteDescription(description: RTCSessionDescriptionInit) {
    this.remoteDescription = description;
    this.become("connecting");
    if (outcome !== "never") setTimeout(() => this.become(outcome as RTCPeerConnectionState), 30);
  }

  become(state: RTCPeerConnectionState) {
    this.connectionState = state;
    this.dispatchEvent(new Event("connectionstatechange"));
  }

  close() {
    this.closed = true;
    this.connectionState = "closed";
  }
}

interface Call {
  url: string;
  method: string;
  headers: Record<string, string>;
  body: unknown;
  credentials: RequestCredentials | undefined;
  signal: AbortSignal | undefined;
}

let calls: Call[];
/** How the relay answers the offer: a status and a Location, or never (until aborted). */
let relay: { status: number; location?: string } | "hang";

function fakeFetch() {
  return vi.fn((input: URL | string, init: RequestInit = {}) => {
    const call: Call = {
      url: String(input),
      method: init.method ?? "GET",
      headers: { ...(init.headers as Record<string, string>) },
      body: init.body,
      credentials: init.credentials,
      signal: init.signal ?? undefined,
    };
    calls.push(call);
    if (call.method === "DELETE") return Promise.resolve({ status: 200 } as Response);
    if (relay === "hang") return new Promise<Response>((_, reject) => init.signal?.addEventListener("abort", () => reject(init.signal!.reason)));
    const { status } = relay;
    if (status !== 201) {
      // As MediaMTX refuses a path nobody publishes yet.
      const body = JSON.stringify({ status: "error", error: "no stream is available on path 'koz/11'" });
      return Promise.resolve({ status, headers: new Headers({ "Content-Type": "application/json" }), text: async () => body } as unknown as Response);
    }
    const headers = new Headers({ "Content-Type": "application/sdp", ...(relay.location ? { Location: relay.location } : {}) });
    return Promise.resolve({ status, headers, text: async () => "v=0\r\na=answer\r\n" } as unknown as Response);
  });
}

beforeEach(() => {
  vi.useFakeTimers();
  peers = [];
  calls = [];
  outcome = "connected";
  gatherAfter = 5;
  relay = { status: 201, location: "/koz/11/whep/7f3c" };
  vi.stubGlobal("RTCPeerConnection", FakePeer);
  vi.stubGlobal("MediaStream", FakeStream);
  vi.stubGlobal("fetch", fakeFetch());
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

/** Starts a connect and keeps its outcome, so a rejection is never left unhandled. */
function start(url: string, options: Parameters<typeof playWhep>[2] = {}) {
  const result: { session?: Awaited<ReturnType<typeof playWhep>>; error?: unknown } = {};
  const done = playWhep(url, "read-token", options).then(
    (session) => (result.session = session),
    (error: unknown) => (result.error = error),
  );
  return { result, done };
}

describe("the WHEP player", () => {
  it("posts a receive-only offer with its candidates and the token, and plays once connected", async () => {
    const { result, done } = start("/koz-video/koz/11/whep");
    await vi.advanceTimersByTimeAsync(100);
    await done;
    expect(result.error).toBeUndefined();
    const peer = peers[0]!;
    expect(peer.transceivers).toEqual([{ kind: "video", init: { direction: "recvonly" } }]);
    expect(calls).toHaveLength(1);
    const post = calls[0]!;
    expect(post).toMatchObject({ url: `${location.origin}/koz-video/koz/11/whep`, method: "POST", credentials: "omit" });
    expect(post.headers).toEqual({ Authorization: "Bearer read-token", "Content-Type": "application/sdp" });
    // Non-trickle: the candidates are in the offer itself.
    expect(post.body).toContain("a=candidate:1 1 udp");
    expect(peer.remoteDescription).toEqual({ type: "answer", sdp: "v=0\r\na=answer\r\n" });
    expect((result.session!.stream as unknown as FakeStream).tracks).toEqual([peer.track]);
  });

  it("ends the session with a DELETE on the Location, under the relay's prefix", async () => {
    const { result, done } = start("/koz-video/koz/11/whep");
    await vi.advanceTimersByTimeAsync(100);
    await done;
    result.session!.close();
    expect(peers[0]!.closed).toBe(true);
    expect(calls[1]).toMatchObject({ url: `${location.origin}/koz-video/koz/11/whep/7f3c`, method: "DELETE", headers: { Authorization: "Bearer read-token" } });
  });

  it("reads a relative Location against the WHEP URL", () => {
    const behindCaddy = new URL("https://daybook.example/koz-video/koz/11/whep");
    const laptop = new URL("http://127.0.0.1:8889/koz/11/whep");
    expect(sessionUrl("/koz/11/whep/7f3c", behindCaddy).href).toBe("https://daybook.example/koz-video/koz/11/whep/7f3c");
    expect(sessionUrl("/koz/11/whep/7f3c", laptop).href).toBe("http://127.0.0.1:8889/koz/11/whep/7f3c");
    expect(sessionUrl("whep/7f3c", behindCaddy).href).toBe("https://daybook.example/koz-video/koz/11/whep/7f3c");
    expect(sessionUrl("/koz-video/koz/11/whep/7f3c", behindCaddy).href).toBe("https://daybook.example/koz-video/koz/11/whep/7f3c");
    expect(sessionUrl("https://relay.example/s/7f3c", laptop).href).toBe("https://relay.example/s/7f3c");
  });

  it("plays from an absolute WHEP URL (a laptop's relay)", async () => {
    const { result, done } = start("http://127.0.0.1:8889/koz/11/whep");
    await vi.advanceTimersByTimeAsync(100);
    await done;
    result.session!.close();
    expect(calls.map((call) => `${call.method} ${call.url}`)).toEqual(["POST http://127.0.0.1:8889/koz/11/whep", "DELETE http://127.0.0.1:8889/koz/11/whep/7f3c"]);
  });

  it("sends the offer after ~2 s with the candidates it has when gathering doesn't finish", async () => {
    gatherAfter = null;
    const { done } = start("/koz-video/koz/11/whep");
    await vi.advanceTimersByTimeAsync(1_990);
    expect(calls).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(100);
    expect(calls).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(100);
    await done;
  });

  it("fails with the status when the relay refuses the offer (404: no video yet)", async () => {
    relay = { status: 404 };
    const { result, done } = start("/koz-video/koz/11/whep");
    await vi.advanceTimersByTimeAsync(100);
    await done;
    expect(result.error).toBeInstanceOf(WhepError);
    expect((result.error as WhepError).status).toBe(404);
    // A refusal's body is never taken for an answer.
    expect(peers[0]!.remoteDescription).toBeNull();
    expect(peers[0]!.closed).toBe(true);
    expect(calls.map((call) => call.method)).toEqual(["POST"]);
  });

  it("fails with 401 on a token the relay refuses", async () => {
    relay = { status: 401 };
    const { result, done } = start("/koz-video/koz/11/whep");
    await vi.advanceTimersByTimeAsync(100);
    await done;
    expect((result.error as WhepError).status).toBe(401);
    expect(peers[0]!.remoteDescription).toBeNull();
  });

  it("times out after ~8 s when the peer never connects, and cleans up", async () => {
    outcome = "never";
    const { result, done } = start("/koz-video/koz/11/whep");
    await vi.advanceTimersByTimeAsync(7_900);
    expect(result.error).toBeUndefined();
    await vi.advanceTimersByTimeAsync(200);
    await done;
    expect(result.error).toBeInstanceOf(WhepError);
    expect((result.error as WhepError).message).toBe("timeout");
    expect(peers[0]!.closed).toBe(true);
    // The relay had made a session: it hears that it's over.
    expect(calls.map((call) => call.method)).toEqual(["POST", "DELETE"]);
  });

  it("times out on a relay that never answers, aborting the request", async () => {
    relay = "hang";
    const { result, done } = start("/koz-video/koz/11/whep");
    await vi.advanceTimersByTimeAsync(8_100);
    await done;
    expect((result.error as WhepError).message).toBe("timeout");
    expect(calls[0]!.signal?.aborted).toBe(true);
    expect(peers[0]!.closed).toBe(true);
  });

  it("fails when the peer fails while connecting", async () => {
    outcome = "failed";
    const { result, done } = start("/koz-video/koz/11/whep");
    await vi.advanceTimersByTimeAsync(100);
    await done;
    expect(result.error).toBeInstanceOf(WhepError);
    expect(peers[0]!.closed).toBe(true);
  });

  it("stops when the caller cancels", async () => {
    gatherAfter = null;
    const controller = new AbortController();
    const { result, done } = start("/koz-video/koz/11/whep", { signal: controller.signal });
    await vi.advanceTimersByTimeAsync(500);
    controller.abort();
    await vi.advanceTimersByTimeAsync(0);
    await done;
    expect((result.error as DOMException).name).toBe("AbortError");
    expect(peers[0]!.closed).toBe(true);
    expect(calls).toHaveLength(0);
  });

  it("reports the video's end once: the connection failed, stayed dropped for 4 s, or the track ended", async () => {
    const ends: WhepEnd[] = [];
    const first = start("/koz-video/koz/11/whep", { onEnd: (reason) => ends.push(reason) });
    await vi.advanceTimersByTimeAsync(100);
    await first.done;
    // A drop that comes back (a phone between Wi-Fi and mobile data) is not an end.
    peers[0]!.become("disconnected");
    await vi.advanceTimersByTimeAsync(3_000);
    peers[0]!.become("connected");
    await vi.advanceTimersByTimeAsync(5_000);
    expect(ends).toEqual([]);
    peers[0]!.become("disconnected");
    await vi.advanceTimersByTimeAsync(4_100);
    peers[0]!.become("failed");
    expect(ends).toEqual(["disconnected"]);

    const second = start("/koz-video/koz/11/whep", { onEnd: (reason) => ends.push(reason) });
    await vi.advanceTimersByTimeAsync(100);
    await second.done;
    peers[1]!.track.dispatchEvent(new Event("ended"));
    expect(ends).toEqual(["disconnected", "ended"]);

    const third = start("/koz-video/koz/11/whep", { onEnd: (reason) => ends.push(reason) });
    await vi.advanceTimersByTimeAsync(100);
    await third.done;
    peers[2]!.become("failed");
    expect(ends).toEqual(["disconnected", "ended", "failed"]);
  });

  it("says nothing of an end it caused itself", async () => {
    const onEnd = vi.fn();
    const { result, done } = start("/koz-video/koz/11/whep", { onEnd });
    await vi.advanceTimersByTimeAsync(100);
    await done;
    result.session!.close();
    peers[0]!.become("failed");
    peers[0]!.track.dispatchEvent(new Event("ended"));
    expect(onEnd).not.toHaveBeenCalled();
  });

  it("keeps one peer while the box hasn't started sending: the same offer again, with the latest token", async () => {
    relay = { status: 404 };
    const player = createWhepPlayer("/koz-video/koz/11/whep");
    const outcome: Array<string> = [];
    const attempt = (token: string) =>
      player.connect(token).then(
        () => outcome.push("connected"),
        (error: WhepError) => outcome.push(String(error.status)),
      );
    let done = attempt("t1");
    await vi.advanceTimersByTimeAsync(100);
    await done;
    done = attempt("t2");
    await vi.advanceTimersByTimeAsync(100);
    await done;
    relay = { status: 201, location: "/koz/11/whep/7f3c" };
    done = attempt("t3");
    await vi.advanceTimersByTimeAsync(100);
    await done;
    expect(outcome).toEqual(["404", "404", "connected"]);
    expect(peers).toHaveLength(1);
    expect(calls.map((call) => call.headers.Authorization)).toEqual(["Bearer t1", "Bearer t2", "Bearer t3"]);
    // The very same offer each time: gathered once.
    expect(new Set(calls.map((call) => call.body)).size).toBe(1);
    expect(peers[0]!.remoteDescription).toEqual({ type: "answer", sdp: "v=0\r\na=answer\r\n" });
    player.close();
    expect(peers[0]!.closed).toBe(true);
    expect(calls.at(-1)).toMatchObject({ method: "DELETE", headers: { Authorization: "Bearer t3" } });
  });

  it("cancels a connect in flight when closed", async () => {
    relay = "hang";
    const player = createWhepPlayer("/koz-video/koz/11/whep");
    let error: unknown;
    const done = player.connect("t1").catch((caught: unknown) => (error = caught));
    await vi.advanceTimersByTimeAsync(100);
    player.close();
    await done;
    expect((error as WhepError).message).toBe("closed");
    expect(calls[0]!.signal?.aborted).toBe(true);
    expect(peers[0]!.closed).toBe(true);
    await expect(player.connect("t2")).rejects.toThrow("closed");
  });
});
