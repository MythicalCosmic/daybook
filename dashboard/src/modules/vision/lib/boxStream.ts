/**
 * The framing of the box's live stream (docs/KOZ.md §12.2): one message after another, each a
 * `uint32` big-endian length, the meta (UTF-8 JSON), a `uint32` big-endian length and the JPEG (0
 * bytes for a ping). `fetch()` hands the body over in chunks that cut messages anywhere, so the
 * parser keeps what it has and gives back every message that is complete.
 */
import type { DirectMeta, DirectPerson } from "../types";

export interface BoxMessage {
  meta: Record<string, unknown>;
  /** A copy: safe to keep after the next `push`. Empty for a ping. */
  jpeg: Uint8Array;
}

/** Far above any real message; a length past these means the stream is broken. */
export const MAX_META_BYTES = 1 << 20;
export const MAX_JPEG_BYTES = 8 << 20;

export class StreamError extends Error {
  override name = "StreamError";
}

const decoder = new TextDecoder();
const encoder = new TextEncoder();

export class StreamParser {
  private buf = new Uint8Array(1 << 16);
  private start = 0;
  private end = 0;

  /** Bytes held back, waiting for the rest of a message. */
  get pending(): number {
    return this.end - this.start;
  }

  push(chunk: Uint8Array): BoxMessage[] {
    this.append(chunk);
    const out: BoxMessage[] = [];
    for (;;) {
      const message = this.next();
      if (!message) break;
      out.push(message);
    }
    this.compact();
    return out;
  }

  private append(chunk: Uint8Array): void {
    if (!chunk.length) return;
    const need = this.end + chunk.length;
    if (need > this.buf.length) {
      const live = this.end - this.start;
      if (live + chunk.length <= this.buf.length) {
        this.buf.copyWithin(0, this.start, this.end);
      } else {
        let size = this.buf.length;
        while (size < live + chunk.length) size *= 2;
        const next = new Uint8Array(size);
        next.set(this.buf.subarray(this.start, this.end), 0);
        this.buf = next;
      }
      this.end = live;
      this.start = 0;
    }
    this.buf.set(chunk, this.end);
    this.end += chunk.length;
  }

  private u32(at: number): number {
    const b = this.buf;
    return ((b[at]! << 24) | (b[at + 1]! << 16) | (b[at + 2]! << 8) | b[at + 3]!) >>> 0;
  }

  private next(): BoxMessage | null {
    const have = this.end - this.start;
    if (have < 4) return null;
    const metaLength = this.u32(this.start);
    if (metaLength > MAX_META_BYTES) throw new StreamError(`meta of ${metaLength} bytes`);
    if (have < 8 + metaLength) return null;
    const jpegLength = this.u32(this.start + 4 + metaLength);
    if (jpegLength > MAX_JPEG_BYTES) throw new StreamError(`JPEG of ${jpegLength} bytes`);
    const total = 8 + metaLength + jpegLength;
    if (have < total) return null;
    const metaStart = this.start + 4;
    let meta: unknown;
    try {
      meta = JSON.parse(decoder.decode(this.buf.subarray(metaStart, metaStart + metaLength)));
    } catch {
      throw new StreamError("meta is not JSON");
    }
    if (!meta || typeof meta !== "object" || Array.isArray(meta)) throw new StreamError("meta is not an object");
    const jpegStart = metaStart + metaLength + 4;
    const jpeg = this.buf.slice(jpegStart, jpegStart + jpegLength);
    this.start += total;
    return { meta: meta as Record<string, unknown>, jpeg };
  }

  private compact(): void {
    if (this.start === this.end) {
      this.start = this.end = 0;
    } else if (this.start > this.buf.length / 2) {
      this.buf.copyWithin(0, this.start, this.end);
      this.end -= this.start;
      this.start = 0;
    }
  }
}

/** One message as the box writes it: for the dev fake box and the tests. */
export function encodeMessage(meta: object, jpeg: Uint8Array = new Uint8Array(0)): Uint8Array {
  const json = encoder.encode(JSON.stringify(meta));
  const out = new Uint8Array(8 + json.length + jpeg.length);
  const view = new DataView(out.buffer);
  view.setUint32(0, json.length);
  out.set(json, 4);
  view.setUint32(4 + json.length, jpeg.length);
  out.set(jpeg, 8 + json.length);
  return out;
}

export function isPing(meta: Record<string, unknown>): boolean {
  return meta.ping === true;
}

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function person(raw: unknown): DirectPerson | null {
  if (!raw || typeof raw !== "object") return null;
  const p = raw as Record<string, unknown>;
  const box = p.box;
  if (typeof p.track !== "number" || !Array.isArray(box) || box.length !== 4 || !box.every((v) => typeof v === "number" && Number.isFinite(v))) return null;
  return {
    track: p.track,
    box: box as [number, number, number, number],
    role: p.role === "staff" ? "staff" : "customer",
    zone: typeof p.zone === "string" ? p.zone : null,
    wait_s: num(p.wait_s),
    age_s: num(p.age_s),
    score: num(p.score),
  };
}

/** A frame's meta, checked; null for a ping or anything that isn't a frame of a camera. */
export function frameMeta(meta: Record<string, unknown>): DirectMeta | null {
  if (isPing(meta) || typeof meta.key !== "string" || !meta.key) return null;
  const w = num(meta.w);
  const h = num(meta.h);
  if (!w || !h) return null;
  const people = Array.isArray(meta.people) ? meta.people.map(person).filter((p): p is DirectPerson => p !== null) : [];
  return {
    key: meta.key,
    seq: num(meta.seq) ?? 0,
    at: typeof meta.at === "string" ? meta.at : new Date().toISOString(),
    w,
    h,
    analysed: meta.analysed !== false,
    fps: num(meta.fps),
    queue: num(meta.queue),
    staff: num(meta.staff),
    entered_today: num(meta.entered_today),
    exited_today: num(meta.exited_today),
    people,
  };
}
