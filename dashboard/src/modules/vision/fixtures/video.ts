/**
 * Fixture mode only: live video through Daybook (docs/KOZ.md §13) without a relay or a box. The
 * fixture server answers `video/?q=` and `POST videos/` as §13.4 and §13.4a say (the budget of
 * `video_kbps`, hd first, then sd in the order asked; `offline` for a box that is off), and the
 * player plays the drawn pharmacy as a real MediaStream (`captureStream`) on the very <video>s the
 * WebRTC video uses: sd 480 px at 8 a second, hd 960 px at 15, with the people's boxes and waits
 * drawn into the frames the way a 0.4 box draws them (§13.3). Like a box, it sends a camera only
 * while it is asked for: the first second answers 404 (the box is starting), and a video nobody asks
 * for in 14 s ends (6 s watched, then 8 s before the box stops it).
 *
 * `localStorage["koz.fixture.video"]`: unset is a 0.4 box; `"03"` a 0.3 box (hd only, the boxes not
 * drawn: the live view draws them from the answer's people); `"off"` no relay at all.
 */
import { useCompanyStore } from "@/stores/company";

import { ROLE_COLOR, WAIT_COLOR } from "../lib/look";
import type { PlayerOptions } from "../lib/videoPool";
import { WhepError, type WhepPlayer } from "../lib/whep";
import type { FramePerson, VideoDenial, VideoFeed, VideoQuality, VideosAnswer, VideosAsk, VideoSource } from "../types";
import { cyclePosition } from "./clock";
import { H, W, drawScene } from "./draw";
import { bodiesAt, framePeople } from "./sim";
import { site, worldFor, type CameraRecord, type World } from "./world";

export type FixtureVideoMode = "04" | "03" | "off";

const COST: Record<VideoQuality, number> = { hd: 1000, sd: 300 };
const LOOK: Record<VideoQuality, { width: number; fps: number }> = { hd: { width: 960, fps: 15 }, sd: { width: 480, fps: 8 } };
/** A camera asked for is "watched as video" this long (§13.4)… */
const WATCHED_MS = 6_000;
/** …and the box stops sending it this long after (§13.3). */
const STOP_AFTER_MS = 8_000;
/** The box takes about this long to start sending a camera it was asked for. */
const STARTUP_MS = 1_200;
const TOKEN_MS = 60_000;

export function videoMode(): FixtureVideoMode {
  try {
    const value = globalThis.localStorage?.getItem("koz.fixture.video");
    return value === "03" || value === "off" ? value : "04";
  } catch {
    return "04";
  }
}

// ─── The fixture server ─────────────────────────────────────────────────────

interface Ask {
  camera: number;
  q: VideoQuality;
  agent: number;
  at: number;
  /** Its place in the ask that came with it (the wall's largest first). */
  order: number;
}

/** What is watched as video now (asked in the last 6 s and given), by `<camera>:<q>`. */
const asks = new Map<string, Ask>();
/** When the box began sending each (a moment after it was first given), by `<camera>:<q>`. */
const sending = new Map<string, number>();
/** When each was last given. */
const lastGiven = new Map<string, number>();

const keyOf = (camera: number, q: VideoQuality) => `${camera}:${q}`;

function forget(now: number): void {
  for (const [key, ask] of asks) if (now - ask.at > WATCHED_MS) asks.delete(key);
  for (const key of sending.keys()) if (now - (lastGiven.get(key) ?? 0) > WATCHED_MS + STOP_AFTER_MS) sending.delete(key);
}

/** Whether the box sends this camera now (and so the relay has it). */
export function isSending(camera: number, q: VideoQuality, now = Date.now()): boolean {
  forget(now);
  const since = sending.get(keyOf(camera, q));
  return since !== undefined && now >= since;
}

function why(world: World, cam: CameraRecord | undefined): VideoDenial | null {
  if (!cam) return "offline";
  const agent = world.agents.find((a) => a.id === cam.agent_id);
  if (!cam.online || !agent?.online) return "offline";
  return null;
}

function source(cam: CameraRecord, q: VideoQuality, mode: FixtureVideoMode): VideoSource {
  return {
    whep: q === "hd" ? `/koz-video/koz/${cam.id}/whep` : `/koz-video/koz/${cam.id}/sd/whep`,
    token: `fx.${cam.id}.${q}.${Date.now() + TOKEN_MS}`,
    q,
    boxes_drawn: mode === "04",
  };
}

/** Notes the asks, then gives each box's budget: every hd, then sd from the most recently asked. */
function grant(world: World, wanted: Array<{ camera: number; q: VideoQuality }>): Map<string, VideoSource | VideoDenial> {
  const now = Date.now();
  const mode = videoMode();
  const out = new Map<string, VideoSource | VideoDenial>();
  forget(now);
  wanted.forEach(({ camera, q }, order) => {
    const cam = world.cameras.find((c) => c.id === camera);
    const denial = why(world, cam);
    if (denial) return out.set(keyOf(camera, q), denial);
    // A 0.3 box sends hd only.
    if (mode === "03" && q === "sd") return out.set(keyOf(camera, q), "no_video");
    asks.set(keyOf(camera, q), { camera, q, agent: cam!.agent_id ?? 0, at: now, order });
  });
  const budget = world.settings.video_kbps ?? 4000;
  const byAgent = new Map<number, Ask[]>();
  for (const ask of asks.values()) byAgent.set(ask.agent, [...(byAgent.get(ask.agent) ?? []), ask]);
  for (const list of byAgent.values()) {
    list.sort((a, b) => (a.q === b.q ? b.at - a.at || a.order - b.order : a.q === "hd" ? -1 : 1));
    let used = 0;
    for (const ask of list) {
      const key = keyOf(ask.camera, ask.q);
      const fits = used + COST[ask.q] <= budget;
      if (fits) {
        used += COST[ask.q];
        if (ask.at === now) {
          lastGiven.set(key, now);
          if (!sending.has(key)) sending.set(key, now + STARTUP_MS);
        }
      } else asks.delete(key);
      if (ask.at === now) {
        const cam = world.cameras.find((c) => c.id === ask.camera)!;
        out.set(key, fits ? source(cam, ask.q, mode) : "budget");
      }
    }
  }
  return out;
}

/** `GET cameras/<id>/video/?q=` (§13.4). */
export function answerVideo(world: World, camera: number, q: VideoQuality): VideoFeed {
  const mode = videoMode();
  const cam = world.cameras.find((c) => c.id === camera);
  const empty = { at: null, w: null, h: null, people: [] as FramePerson[] };
  if (mode === "off") return { video: null, denied: null, ...empty };
  const result = grant(world, [{ camera, q }]).get(keyOf(camera, q));
  if (!result || typeof result === "string") return { video: null, denied: result ?? null, ...empty };
  // A 0.3 box sends its boxes as meta after each analysis: the latest are in the answer.
  if (mode === "03" && cam) return { video: result, denied: null, at: new Date().toISOString(), w: W, h: H, people: peopleOf(cam) };
  return { video: result, denied: null, ...empty };
}

/** `POST videos/` (§13.4a). */
export function answerVideos(world: World, ask: VideosAsk): VideosAnswer {
  const mode = videoMode();
  const wanted = [...(ask.hd ?? []).map((camera) => ({ camera, q: "hd" as const })), ...(ask.sd ?? []).map((camera) => ({ camera, q: "sd" as const }))]
    .filter((item) => world.cameras.some((c) => c.id === item.camera))
    .slice(0, 30);
  const answer: VideosAnswer = { videos: {}, denied: {} };
  if (mode === "off") return answer;
  for (const [key, result] of grant(world, wanted)) {
    const [camera, q] = key.split(":") as [string, VideoQuality];
    if (typeof result === "string") answer.denied[camera] = result;
    else (answer.videos[camera] ??= {})[q] = result;
  }
  return answer;
}

function world(): World {
  return worldFor(useCompanyStore().currentId ?? 0);
}

function peopleOf(cam: CameraRecord): FramePerson[] {
  if (!cam.enabled) return [];
  const where = site(cam.variant);
  const scene = where.scenes[cam.scene];
  const { t, cycle } = cyclePosition(where.offset);
  return framePeople({ ...scene, zones: cam.zones }, bodiesAt(scene, t), cycle);
}

// ─── The player ─────────────────────────────────────────────────────────────

/** A WHEP player for `/koz-video/koz/<id>[/sd]/whep`: the drawn scene, as the relay would play it. */
export function fixtureWhepPlayer(url: string, options: PlayerOptions): WhepPlayer {
  const match = /\/koz\/(\d+)(\/sd)?\/whep$/.exec(url);
  const camera = Number(match?.[1] ?? 0);
  const q: VideoQuality = match?.[2] ? "sd" : "hd";
  const look = LOOK[q];
  const width = look.width;
  const height = Math.round((width * H) / W);
  const el = document.createElement("canvas");
  el.width = width;
  el.height = height;
  const ctx = el.getContext("2d")!;
  let stream: MediaStream | null = null;
  let timer: ReturnType<typeof setInterval> | undefined;
  let closed = false;
  let ended = false;

  function frame(): void {
    const w = world();
    const cam = w.cameras.find((c) => c.id === camera);
    // The box stopped sending (nobody asked) or went offline: the track ends, as the relay's does.
    if (!cam || why(w, cam) || !isSending(camera, q)) return end();
    const where = site(cam.variant);
    const scene = where.scenes[cam.scene];
    const { t, cycle } = cyclePosition(where.offset);
    const bodies = bodiesAt(scene, t);
    ctx.setTransform(width / W, 0, 0, height / H, 0, 0);
    drawScene({ kind: cam.scene, variant: cam.variant, bodies, zones: cam.zones }, { el, ctx });
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    if (videoMode() === "04" && cam.enabled) drawBoxes(ctx, framePeople({ ...scene, zones: cam.zones }, bodies, cycle), width, height, w.settings.queue_wait_s, q);
  }

  function end(): void {
    if (ended) return;
    ended = true;
    clearInterval(timer);
    for (const track of stream?.getTracks() ?? []) track.stop();
    if (!closed) options.onEnd("ended");
  }

  return {
    get stream() {
      return stream as MediaStream;
    },
    async connect(token: string, signal?: AbortSignal): Promise<void> {
      await wait(40 + Math.random() * 60, signal);
      if (closed) throw new WhepError("closed");
      const [, , , expires] = token.split(".");
      if (!expires || Number(expires) < Date.now()) throw new WhepError("WHEP answered 401", 401);
      if (!isSending(camera, q)) throw new WhepError("WHEP answered 404", 404);
      // ICE and the first keyframe.
      await wait(120 + Math.random() * 120, signal);
      if (closed) throw new WhepError("closed");
      frame();
      stream = el.captureStream(look.fps);
      timer = setInterval(frame, 1000 / look.fps);
    },
    close(): void {
      if (closed) return;
      closed = true;
      clearInterval(timer);
      for (const track of stream?.getTracks() ?? []) track.stop();
    },
    get closed() {
      return closed;
    },
  };
}

function wait(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => {
      clearTimeout(timer);
      reject(signal.reason);
    });
  });
}

/**
 * The boxes as a 0.4 box draws them into its video (§13.3): a customer's box in the customer
 * colour, staff in mint without a word, and a wait in a queue zone as a small pill above the box,
 * amber from half the rule and coral from the rule. Nothing else is written; zones are not drawn.
 */
function drawBoxes(ctx: CanvasRenderingContext2D, people: FramePerson[], width: number, height: number, rule: number, q: VideoQuality): void {
  const scale = q === "hd" ? 1 : 0.62;
  ctx.lineJoin = "round";
  for (const person of people) {
    const [x, y, w, h] = person.box;
    const px = x * width;
    const py = y * height;
    const pw = w * width;
    const ph = h * height;
    if (pw < 2 || ph < 2) continue;
    const wait = person.role === "customer" && typeof person.wait_s === "number" ? person.wait_s : null;
    const color = person.role === "staff" ? ROLE_COLOR.staff : wait !== null && wait >= rule ? WAIT_COLOR.over : ROLE_COLOR.customer;
    const radius = Math.min(10 * scale, pw * 0.14);
    ctx.lineWidth = 4.5 * scale;
    ctx.strokeStyle = "rgba(0,0,0,0.4)";
    rounded(ctx, px, py, pw, ph, radius);
    ctx.stroke();
    ctx.lineWidth = 2.2 * scale;
    ctx.strokeStyle = color;
    rounded(ctx, px, py, pw, ph, radius);
    ctx.stroke();
    if (wait === null) continue;
    const text = `${Math.floor(wait / 60)}:${String(Math.floor(wait % 60)).padStart(2, "0")}`;
    ctx.font = `600 ${Math.round(13 * scale + 2)}px ui-sans-serif, system-ui, sans-serif`;
    const tw = ctx.measureText(text).width + 14 * scale + 4;
    const th = 18 * scale + 4;
    const tx = Math.min(width - tw - 2, Math.max(2, px + pw / 2 - tw / 2));
    const ty = Math.max(2, py - th - 4 * scale);
    ctx.fillStyle = "rgba(16,13,10,0.8)";
    rounded(ctx, tx, ty, tw, th, th / 2);
    ctx.fill();
    ctx.fillStyle = wait >= rule ? WAIT_COLOR.over : wait >= rule / 2 ? WAIT_COLOR.long : WAIT_COLOR.calm;
    ctx.textBaseline = "middle";
    ctx.textAlign = "center";
    ctx.fillText(text, tx + tw / 2, ty + th / 2 + 0.5);
    ctx.textAlign = "start";
  }
}

function rounded(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number): void {
  const radius = Math.max(0, Math.min(r, w / 2, h / 2));
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.arcTo(x + w, y, x + w, y + h, radius);
  ctx.arcTo(x + w, y + h, x, y + h, radius);
  ctx.arcTo(x, y + h, x, y, radius);
  ctx.arcTo(x, y, x + w, y, radius);
  ctx.closePath();
}
