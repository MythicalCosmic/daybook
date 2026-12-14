/**
 * A minimal WHEP player for a camera's live video (docs/KOZ.md §13.4; WHEP is RFC 9725).
 *
 * One RTCPeerConnection with a single receive-only video transceiver, and no trickle: the offer
 * waits for its ICE candidates (at most ~2 s, then it goes with those it has), and is POSTed whole
 * with `Authorization: Bearer <token>` and `Content-Type: application/sdp`. The relay answers 201
 * with the answer as the body and the session's URL in `Location`, which a DELETE ends on close.
 * No ICE servers: the relay has a public address (§13.6), and its candidates are in the answer.
 *
 * `createWhepPlayer` keeps its peer across the relay's 404s: a 404 means the box hasn't started
 * sending yet, and the same offer is simply POSTed again (with the latest token) a second later,
 * so a camera that takes a while to start never costs more than one peer connection. `connect`
 * resolves once the peer is connected, within ~8 s, else it rejects. From then on the video's own
 * end (the connection failed, stayed disconnected for 4 s, or the track ended) is reported once
 * through `onEnd`; a `close()` reports nothing. `playWhep` is the one-shot form: one POST, and the
 * peer closed on any failure.
 */

/** One connect, from the offer to a connected peer. */
const CONNECT_TIMEOUT_MS = 8_000;
/** How long the offer waits for its ICE candidates before it goes with those it has. */
const ICE_GATHER_MS = 2_000;
/** A "disconnected" peer often comes back by itself (a phone between Wi-Fi and mobile data). */
const DISCONNECT_GRACE_MS = 4_000;

export class WhepError extends Error {
  /** The HTTP status of a refused offer (404: the relay has no video of that camera yet), else null. */
  readonly status: number | null;

  constructor(message: string, status: number | null = null) {
    super(message);
    this.name = "WhepError";
    this.status = status;
  }
}

export type WhepEnd = "failed" | "disconnected" | "ended";

export interface WhepSession {
  /** The camera's video, for a <video>'s `srcObject`. */
  readonly stream: MediaStream;
  /** Closes the peer and DELETEs the session on the relay (best effort). */
  close(): void;
}

export interface WhepOptions {
  /** Cancels the connect: it rejects with the signal's reason. */
  signal?: AbortSignal;
  /** Once connected, the video ended by itself. Called at most once, never after `close()`. */
  onEnd?: (reason: WhepEnd) => void;
  timeoutMs?: number;
  iceGatherMs?: number;
  disconnectGraceMs?: number;
}

export interface WhepPlayer {
  /** The camera's video (one track, live once connected), for every <video> that shows it. */
  readonly stream: MediaStream;
  /**
   * POSTs the offer with this token and resolves once the peer is connected. A refused offer
   * rejects with its status: after a 404 the player may be asked again; after anything else it
   * should be closed.
   */
  connect(token: string, signal?: AbortSignal): Promise<void>;
  close(): void;
  readonly closed: boolean;
}

export function createWhepPlayer(url: string, options: Omit<WhepOptions, "signal"> = {}): WhepPlayer {
  if (typeof RTCPeerConnection === "undefined") throw new WhepError("WebRTC is not available");
  // `whep` may be on this site (`/koz-video/…`) or absolute (a laptop's relay).
  const endpoint = new URL(url, globalThis.location?.href);
  const pc = new RTCPeerConnection();
  const { receiver } = pc.addTransceiver("video", { direction: "recvonly" });
  const stream = new MediaStream([receiver.track]);
  /** The offer with its candidates, made once and POSTed again after a 404. */
  let offer: Promise<string> | null = null;
  let session: URL | null = null;
  let token = "";
  let connected = false;
  let closed = false;
  /** Closed, or its end reported: nothing more is said. */
  let over = false;
  let graceTimer: ReturnType<typeof setTimeout> | undefined;
  /** The connect in flight: `close()` cancels it. */
  let current: AbortController | null = null;

  function end(reason: WhepEnd): void {
    clearTimeout(graceTimer);
    if (over) return;
    over = true;
    options.onEnd?.(reason);
  }

  function close(): void {
    if (closed) return;
    closed = over = true;
    clearTimeout(graceTimer);
    current?.abort(new WhepError("closed"));
    pc.close();
    // The relay would notice the peer going anyway; the DELETE only says it at once.
    if (session) void fetch(session, { method: "DELETE", headers: { Authorization: `Bearer ${token}` }, credentials: "omit" }).catch(() => undefined);
    session = null;
  }

  /** Made once (a cancelled connect doesn't cancel it: the next one uses it), again only if it failed. */
  function makeOffer(): Promise<string> {
    const made = (async () => {
      await pc.setLocalDescription(await pc.createOffer());
      await iceGathered(pc, options.iceGatherMs ?? ICE_GATHER_MS, new AbortController().signal);
      return pc.localDescription?.sdp ?? "";
    })();
    made.catch(() => {
      if (offer === made) offer = null;
    });
    return made;
  }

  async function connect(nextToken: string, signal?: AbortSignal): Promise<void> {
    if (closed) throw new WhepError("closed");
    if (connected) return;
    // One signal for the whole connect: the caller's, or the timeout.
    const controller = new AbortController();
    current = controller;
    const timer = setTimeout(() => controller.abort(new WhepError("timeout")), options.timeoutMs ?? CONNECT_TIMEOUT_MS);
    const cancel = () => controller.abort(signal?.reason);
    if (signal?.aborted) cancel();
    else signal?.addEventListener("abort", cancel, { once: true });
    try {
      offer ??= makeOffer();
      const sdp = await abortable(offer, controller.signal);
      if (closed) throw new WhepError("closed");
      token = nextToken;
      const response = await fetch(endpoint, {
        method: "POST",
        headers: { Authorization: `Bearer ${nextToken}`, "Content-Type": "application/sdp" },
        body: sdp,
        // The token is the only credential: no cookies, so a relay on another origin may answer `*`.
        credentials: "omit",
        signal: controller.signal,
      });
      if (response.status !== 201) throw new WhepError(`WHEP answered ${response.status}`, response.status);
      const location = response.headers.get("Location");
      if (location) session = sessionUrl(location, endpoint);
      await pc.setRemoteDescription({ type: "answer", sdp: await response.text() });
      await connectedPeer(pc, controller.signal);
      connected = true;
      pc.addEventListener("connectionstatechange", () => {
        const state = pc.connectionState;
        if (state === "failed") end("failed");
        else if (state === "disconnected") {
          clearTimeout(graceTimer);
          graceTimer = setTimeout(() => {
            if (pc.connectionState === "disconnected" || pc.connectionState === "failed") end("disconnected");
          }, options.disconnectGraceMs ?? DISCONNECT_GRACE_MS);
        } else if (state === "connected") clearTimeout(graceTimer);
      });
      receiver.track.addEventListener("ended", () => end("ended"));
    } catch (error) {
      // A timeout or a cancel says so, rather than as the fetch's AbortError.
      throw controller.signal.aborted ? controller.signal.reason : error;
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener("abort", cancel);
      if (current === controller) current = null;
    }
  }

  return {
    stream,
    connect,
    close,
    get closed() {
      return closed;
    },
  };
}

/** One POST: the session once connected, and the peer closed on any failure. */
export async function playWhep(url: string, token: string, options: WhepOptions = {}): Promise<WhepSession> {
  const player = createWhepPlayer(url, options);
  try {
    await player.connect(token, options.signal);
    return { stream: player.stream, close: player.close };
  } catch (error) {
    player.close();
    throw error;
  }
}

/**
 * The session's URL: the 201's `Location` resolved against the WHEP URL. MediaMTX gives a path
 * from its own root (`/koz/11/whep/<id>`); behind a proxy that serves it under a prefix
 * (`/koz-video/`), that path lacks the prefix. When the WHEP path ends with the Location's path up
 * to its last segment, the prefix is put back.
 */
export function sessionUrl(location: string, endpoint: URL): URL {
  const url = new URL(location, endpoint);
  const base = url.pathname.slice(0, url.pathname.lastIndexOf("/"));
  const rooted = location.startsWith("/") && !location.startsWith("//");
  if (rooted && base && endpoint.pathname !== base && endpoint.pathname.endsWith(base)) {
    url.pathname = endpoint.pathname.slice(0, -base.length) + url.pathname;
  }
  return url;
}

/** A promise that rejects with the signal's reason when it aborts first. */
function abortable<T>(promise: Promise<T>, signal: AbortSignal): Promise<T> {
  if (signal.aborted) return Promise.reject(signal.reason);
  return new Promise((resolve, reject) => {
    const abort = () => reject(signal.reason);
    signal.addEventListener("abort", abort, { once: true });
    promise.then(
      (value) => {
        signal.removeEventListener("abort", abort);
        resolve(value);
      },
      (error: unknown) => {
        signal.removeEventListener("abort", abort);
        reject(error);
      },
    );
  });
}

/** The offer's ICE candidates: all of them, or after `ms` those found so far. */
function iceGathered(pc: RTCPeerConnection, ms: number, signal: AbortSignal): Promise<void> {
  return waitFor(pc, "icegatheringstatechange", () => (pc.iceGatheringState === "complete" ? "ok" : null), signal, ms);
}

/** The peer connected; one that failed or closed instead is an error. */
function connectedPeer(pc: RTCPeerConnection, signal: AbortSignal): Promise<void> {
  return waitFor(
    pc,
    "connectionstatechange",
    () => (pc.connectionState === "connected" ? "ok" : pc.connectionState === "failed" || pc.connectionState === "closed" ? "failed" : null),
    signal,
  );
}

/**
 * Waits on one of the peer's events until `test` says "ok" (resolves) or "failed" (rejects). After
 * `ms`, when given, it resolves anyway. The signal's abort rejects with its reason.
 */
function waitFor(
  pc: RTCPeerConnection,
  event: "icegatheringstatechange" | "connectionstatechange",
  test: () => "ok" | "failed" | null,
  signal: AbortSignal,
  ms?: number,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = ms === undefined ? undefined : setTimeout(() => finish(resolve), ms);
    const check = () => {
      const result = test();
      if (result === "ok") finish(resolve);
      else if (result === "failed") finish(() => reject(new WhepError(`connection ${pc.connectionState}`)));
    };
    const abort = () => finish(() => reject(signal.reason));
    function finish(then: () => void): void {
      clearTimeout(timer);
      pc.removeEventListener(event, check);
      signal.removeEventListener("abort", abort);
      then();
    }
    if (signal.aborted) return abort();
    pc.addEventListener(event, check);
    signal.addEventListener("abort", abort, { once: true });
    check();
  });
}
