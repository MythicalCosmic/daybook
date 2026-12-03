/**
 * A minimal WHEP player for a camera's live video (docs/KOZ.md §13.4; WHEP is RFC 9725).
 *
 * One RTCPeerConnection with a single receive-only video transceiver, and no trickle: the offer
 * waits for its ICE candidates (at most ~2 s, then it goes with those it has), and is POSTed whole
 * with `Authorization: Bearer <token>` and `Content-Type: application/sdp`. The relay answers 201
 * with the answer as the body and the session's URL in `Location`, which a DELETE ends on close.
 * No ICE servers: the relay has a public address (§13.6), and its candidates are in the answer.
 *
 * `playWhep` resolves once the peer is connected, within ~8 s, else it rejects and cleans up. From
 * then on the video's own end (the connection failed or dropped, or the track ended) is reported
 * once through `onEnd`; a `close()` reports nothing.
 */

/** The whole connect, from the offer to a connected peer. */
const CONNECT_TIMEOUT_MS = 8_000;
/** How long the offer waits for its ICE candidates before it goes with those it has. */
const ICE_GATHER_MS = 2_000;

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
}

export async function playWhep(url: string, token: string, options: WhepOptions = {}): Promise<WhepSession> {
  if (typeof RTCPeerConnection === "undefined") throw new WhepError("WebRTC is not available");
  // `whep` may be on this site (`/koz-video/…`) or absolute (a laptop's relay).
  const endpoint = new URL(url, globalThis.location?.href);
  const auth = { Authorization: `Bearer ${token}` };

  // One signal for the whole connect: the caller's, or the timeout.
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(new WhepError("timeout")), options.timeoutMs ?? CONNECT_TIMEOUT_MS);
  const cancel = () => controller.abort(options.signal?.reason);
  if (options.signal?.aborted) cancel();
  else options.signal?.addEventListener("abort", cancel, { once: true });

  const pc = new RTCPeerConnection();
  let session: URL | null = null;
  /** Closed, or its end reported: nothing more is said. */
  let over = false;

  function close(): void {
    over = true;
    pc.close();
    // The relay would notice the peer going anyway; the DELETE only says it at once.
    if (session) void fetch(session, { method: "DELETE", headers: auth, credentials: "omit" }).catch(() => undefined);
    session = null;
  }

  try {
    const { receiver } = pc.addTransceiver("video", { direction: "recvonly" });
    const stream = new MediaStream([receiver.track]);
    await pc.setLocalDescription(await pc.createOffer());
    await iceGathered(pc, options.iceGatherMs ?? ICE_GATHER_MS, controller.signal);
    const response = await fetch(endpoint, {
      method: "POST",
      headers: { ...auth, "Content-Type": "application/sdp" },
      body: pc.localDescription?.sdp ?? "",
      // The token is the only credential: no cookies, so a relay on another origin may answer `*`.
      credentials: "omit",
      signal: controller.signal,
    });
    if (response.status !== 201) throw new WhepError(`WHEP answered ${response.status}`, response.status);
    const location = response.headers.get("Location");
    if (location) session = sessionUrl(location, endpoint);
    await pc.setRemoteDescription({ type: "answer", sdp: await response.text() });
    await connected(pc, controller.signal);

    const end = (reason: WhepEnd) => {
      if (over) return;
      over = true;
      options.onEnd?.(reason);
    };
    pc.addEventListener("connectionstatechange", () => {
      if (pc.connectionState === "failed" || pc.connectionState === "disconnected") end(pc.connectionState);
    });
    receiver.track.addEventListener("ended", () => end("ended"));
    return { stream, close };
  } catch (error) {
    close();
    // A timeout or a cancel says so, rather than as the fetch's AbortError.
    throw controller.signal.aborted ? controller.signal.reason : error;
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener("abort", cancel);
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

/** The offer's ICE candidates: all of them, or after `ms` those found so far. */
function iceGathered(pc: RTCPeerConnection, ms: number, signal: AbortSignal): Promise<void> {
  return waitFor(pc, "icegatheringstatechange", () => (pc.iceGatheringState === "complete" ? "ok" : null), signal, ms);
}

/** The peer connected; one that failed or closed instead is an error. */
function connected(pc: RTCPeerConnection, signal: AbortSignal): Promise<void> {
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
