/**
 * Box-direct (docs/KOZ.md §12): when the dashboard runs on the PC of the Ko‘z box, the live view
 * takes its pictures straight from the box at http://127.0.0.1:8737 instead of through Daybook.
 * These are the plain rules: when the dashboard may even ask (only from a loopback or private
 * address, or when someone switched it on, so a production page never makes the browser ask about
 * the local network), which of Daybook's cameras the box has, and the stream's address.
 */
import type { BoxHello, Camera } from "../types";

export const BOX_ORIGIN = "http://127.0.0.1:8737";
/** `localStorage[DIRECT_FLAG] === "1"` turns box-direct on anywhere; `"0"` turns it off. */
export const DIRECT_FLAG = "koz.direct";
/** The contract's limit of cameras in one stream. */
export const STREAM_MAX_KEYS = 32;

// What the box sustains for 24 cameras on this kind of PC (measured with its fake 24-channel NVR):
// small tiles at 480 px, the focus at 960 px, both with `predict=1`, so between two analyses the
// box sends the camera's newer pictures with each box moved along its track (docs/KOZ.md §12.2).
export const WALL = { fps: 6, width: 480 } as const;
export const FOCUS = { fps: 12, width: 960 } as const;

function ipv4(host: string): number[] | null {
  const parts = host.split(".");
  if (parts.length !== 4) return null;
  const out = parts.map((part) => (/^\d{1,3}$/.test(part) ? Number(part) : NaN));
  return out.every((n) => Number.isInteger(n) && n >= 0 && n <= 255) ? out : null;
}

function bare(hostname: string): string {
  return hostname.trim().toLowerCase().replace(/^\[|\]$/g, "");
}

export function isLoopbackHost(hostname: string): boolean {
  const host = bare(hostname);
  if (host === "localhost" || host.endsWith(".localhost") || host === "::1") return true;
  const v4 = ipv4(host);
  return v4 !== null && v4[0] === 127;
}

/** Loopback, RFC 1918, link-local and IPv6 unique-local addresses, and `*.local` names. */
export function isPrivateHost(hostname: string): boolean {
  const host = bare(hostname);
  if (isLoopbackHost(host)) return true;
  if (host.endsWith(".local")) return true;
  const v4 = ipv4(host);
  if (v4) {
    const [a, b] = v4 as [number, number, number, number];
    return a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 169 && b === 254);
  }
  return /^f[cd][0-9a-f]{2}:/.test(host) || host.startsWith("fe80:");
}

/** May this page ask the box at all (§12.1)? */
export function directAllowed(hostname: string, flag: string | null | undefined): boolean {
  if (flag === "0") return false;
  if (flag === "1") return true;
  return isPrivateHost(hostname);
}

/** The flag as stored, or null where storage is blocked. */
export function readFlag(storage: Pick<Storage, "getItem"> | undefined = globalThis.localStorage): string | null {
  try {
    return storage?.getItem(DIRECT_FLAG) ?? null;
  } catch {
    return null;
  }
}

/** Daybook's camera id → the box's key, for the cameras of the box that answered. */
export function directKeys(cameras: readonly Pick<Camera, "id" | "key" | "agent_id">[], hello: BoxHello | null): Map<number, string> {
  const out = new Map<number, string>();
  const agent = hello?.agent?.id;
  if (agent === undefined || agent === null) return out;
  const keys = new Set(hello!.cameras.map((camera) => camera.key));
  for (const camera of cameras) if (camera.agent_id === agent && keys.has(camera.key)) out.set(camera.id, camera.key);
  return out;
}

export function streamUrl(base: string, keys: readonly string[], fps: number, width: number): string {
  const query = new URLSearchParams({ keys: keys.join(","), fps: String(Math.round(fps)), width: String(Math.round(width)), predict: "1" });
  return `${base}/local/stream?${query.toString()}`;
}

/** Splits a stream's cameras into groups the box accepts, in a stable order. */
export function streamGroups(keys: Iterable<string>, max = STREAM_MAX_KEYS): string[][] {
  const sorted = [...new Set(keys)].sort();
  const out: string[][] = [];
  for (let i = 0; i < sorted.length; i += max) out.push(sorted.slice(i, i + max));
  return out;
}

const BACKOFF_MS = [1_000, 2_000, 5_000, 10_000, 20_000, 30_000];
export function backoffMs(attempt: number): number {
  return BACKOFF_MS[Math.min(Math.max(0, attempt), BACKOFF_MS.length - 1)]!;
}

/** What the header chip says about the box: how many cameras it has and what finds the people. */
export function boxSummary(hello: BoxHello | null): { cameras: number; online: number; device: "gpu" | "cpu" | null; fps: number | null } | null {
  if (!hello?.agent) return null;
  const device = hello.device ? (/cuda|gpu|tensorrt|directml|rocm/i.test(hello.device) ? "gpu" : "cpu") : null;
  const rates = hello.cameras.map((camera) => camera.fps).filter((fps): fps is number => typeof fps === "number" && fps > 0);
  return {
    cameras: hello.cameras.length,
    online: hello.cameras.filter((camera) => camera.online).length,
    device,
    fps: rates.length ? Math.round((rates.reduce((a, b) => a + b, 0) / rates.length) * 10) / 10 : null,
  };
}

/** A hello that isn't one is an error: the box answered something else on that port. */
export function parseHello(raw: unknown): BoxHello {
  if (!raw || typeof raw !== "object" || !Array.isArray((raw as BoxHello).cameras)) throw new Error("not a Ko‘z box");
  const hello = raw as BoxHello;
  return {
    version: String(hello.version ?? ""),
    agent: hello.agent && typeof hello.agent.id === "number" ? hello.agent : null,
    server: typeof hello.server === "string" ? hello.server : null,
    detector: hello.detector ?? null,
    device: hello.device ?? null,
    max_fps: typeof hello.max_fps === "number" ? hello.max_fps : null,
    cameras: hello.cameras
      .filter((camera) => camera && typeof camera.key === "string")
      .map((camera) => ({
        key: camera.key,
        name: String(camera.name ?? camera.key),
        online: camera.online !== false,
        enabled: camera.enabled !== false,
        w: typeof camera.w === "number" ? camera.w : null,
        h: typeof camera.h === "number" ? camera.h : null,
        fps: typeof camera.fps === "number" ? camera.fps : null,
      })),
  };
}
