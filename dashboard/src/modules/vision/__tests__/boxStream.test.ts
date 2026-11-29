/**
 * The box's live stream framing (docs/KOZ.md §12.2): u32 BE meta length, meta JSON, u32 BE JPEG
 * length, JPEG. `fetch()` cuts the body anywhere, so messages must come back whole whatever the
 * chunks, a ping has no JPEG, and a broken stream says so instead of reading garbage.
 */
import { describe, expect, it } from "vitest";

import { MAX_META_BYTES, StreamError, StreamParser, encodeMessage, frameMeta, isPing } from "../lib/boxStream";

const jpeg = (n: number, fill = 7) => new Uint8Array(n).fill(fill);
const frame = (key: string, seq: number, extra: Record<string, unknown> = {}) => ({ key, seq, at: "2026-11-30T09:12:01.250Z", w: 640, h: 360, analysed: true, people: [], ...extra });

describe("the framing parser", () => {
  it("reads one message back as it was written", () => {
    const parser = new StreamParser();
    const out = parser.push(encodeMessage(frame("nvr:3", 1), jpeg(10)));
    expect(out).toHaveLength(1);
    expect(out[0]!.meta).toMatchObject({ key: "nvr:3", seq: 1 });
    expect([...out[0]!.jpeg]).toEqual([...jpeg(10)]);
    expect(parser.pending).toBe(0);
  });

  it("puts messages cut into single bytes back together", () => {
    const bytes = new Uint8Array([...encodeMessage(frame("nvr:1", 1), jpeg(300, 1)), ...encodeMessage({ ping: true }), ...encodeMessage(frame("nvr:2", 2), jpeg(5, 2))]);
    const parser = new StreamParser();
    const got = [];
    for (const byte of bytes) got.push(...parser.push(new Uint8Array([byte])));
    expect(got.map((m) => m.meta.key ?? "ping")).toEqual(["nvr:1", "ping", "nvr:2"]);
    expect(got[0]!.jpeg.length).toBe(300);
    expect(got[1]!.jpeg.length).toBe(0);
    expect(got[2]!.jpeg[0]).toBe(2);
  });

  it("reads several messages from one chunk and keeps the half one for later", () => {
    const a = encodeMessage(frame("a", 1), jpeg(40));
    const b = encodeMessage(frame("b", 2), jpeg(60_000));
    const all = new Uint8Array([...a, ...b]);
    const parser = new StreamParser();
    const first = parser.push(all.subarray(0, a.length + 100));
    expect(first.map((m) => m.meta.key)).toEqual(["a"]);
    expect(parser.pending).toBe(100);
    const second = parser.push(all.subarray(a.length + 100));
    expect(second.map((m) => m.meta.key)).toEqual(["b"]);
    expect(second[0]!.jpeg.length).toBe(60_000);
  });

  it("hands out copies: a JPEG stays intact after more bytes arrive", () => {
    const parser = new StreamParser();
    const [first] = parser.push(encodeMessage(frame("a", 1), jpeg(8, 9)));
    parser.push(encodeMessage(frame("b", 2), jpeg(8, 3)));
    expect([...first!.jpeg]).toEqual([...jpeg(8, 9)]);
  });

  it("grows for a big picture and keeps going", () => {
    const parser = new StreamParser();
    const big = encodeMessage(frame("big", 1), jpeg(400_000, 5));
    const out = [...parser.push(big.subarray(0, 1000)), ...parser.push(big.subarray(1000))];
    expect(out).toHaveLength(1);
    expect(out[0]!.jpeg.length).toBe(400_000);
    expect(parser.push(encodeMessage(frame("next", 2), jpeg(3)))[0]!.meta.key).toBe("next");
  });

  it("refuses a length no box would send, and meta that isn't a JSON object", () => {
    const huge = new Uint8Array(8);
    new DataView(huge.buffer).setUint32(0, MAX_META_BYTES + 1);
    expect(() => new StreamParser().push(huge)).toThrow(StreamError);
    const text = new TextEncoder().encode("not json");
    const bad = new Uint8Array(8 + text.length);
    new DataView(bad.buffer).setUint32(0, text.length);
    bad.set(text, 4);
    expect(() => new StreamParser().push(bad)).toThrow(StreamError);
    expect(() => new StreamParser().push(encodeMessage([1, 2] as unknown as object))).toThrow(StreamError);
  });
});

describe("a frame's meta", () => {
  it("tells pings from frames", () => {
    expect(isPing({ ping: true, at: "x" })).toBe(true);
    expect(frameMeta({ ping: true })).toBeNull();
  });

  it("keeps the people that are well formed, with their age and score", () => {
    const meta = frameMeta(
      frame("nvr:3", 7, {
        people: [
          { track: 17, box: [0.31, 0.22, 0.12, 0.55], role: "customer", zone: "q1", wait_s: 45, age_s: 61, score: 0.87 },
          { track: 18, box: [0.1, 0.1], role: "staff" },
          { track: "x", box: [0, 0, 0.1, 0.1] },
          { track: 19, box: [0.5, 0.2, 0.1, 0.4], role: "staff", zone: "s1" },
        ],
        entered_today: 41,
        exited_today: 37,
      }),
    );
    expect(meta).not.toBeNull();
    expect(meta!.people.map((p) => p.track)).toEqual([17, 19]);
    expect(meta!.people[0]).toMatchObject({ wait_s: 45, age_s: 61, score: 0.87, zone: "q1" });
    expect(meta!.people[1]).toMatchObject({ role: "staff", wait_s: null });
    expect(meta).toMatchObject({ entered_today: 41, exited_today: 37, analysed: true });
  });

  it("reads a camera that isn't analysed, and drops frames without a key or size", () => {
    expect(frameMeta(frame("nvr:4", 1, { analysed: false }))!.analysed).toBe(false);
    expect(frameMeta({ seq: 1, w: 640, h: 360 })).toBeNull();
    expect(frameMeta({ key: "nvr:1", w: 0, h: 360 })).toBeNull();
  });
});
