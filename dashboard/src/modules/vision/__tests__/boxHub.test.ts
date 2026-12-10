/**
 * The box-direct hub (docs/KOZ.md §12) against a fake box: it asks who the box is, maps this
 * company's cameras to the box's keys, opens one stream for the wall and one for the camera in
 * focus with the contract's rates, hands each frame to the pictures of its camera, stops a stream
 * nobody watches, and stays out of the way when the box doesn't answer or may not be asked.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { effectScope, type EffectScope } from "vue";

import { encodeMessage } from "../lib/boxStream";
import { createBoxDirect, type BoxDirect, type BoxTransport, type DirectFrame } from "../lib/useBoxDirect";
import type { BoxHello, Camera } from "../types";

interface FakeStream {
  keys: string[];
  fps: number;
  width: number;
  signal: AbortSignal;
  push(bytes: Uint8Array): void;
}

function fakeBox(hello: BoxHello | Error) {
  const streams: FakeStream[] = [];
  const transport: BoxTransport = {
    hello: vi.fn(async () => {
      if (hello instanceof Error) throw hello;
      return hello;
    }),
    stream: vi.fn(async (keys: string[], fps: number, width: number, signal: AbortSignal) => {
      let push: (bytes: Uint8Array) => void = () => undefined;
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          push = (bytes) => controller.enqueue(bytes);
          signal.addEventListener("abort", () => {
            try {
              controller.close();
            } catch {
              // closed
            }
          });
        },
      });
      streams.push({ keys, fps, width, signal, push: (bytes) => push(bytes) });
      return body;
    }),
    heat: vi.fn(async (key: string) => ({ key, since: "", gw: 2, gh: 1, max: 3, cells: [0, 3] })),
  };
  return { transport, streams };
}

const HELLO: BoxHello = {
  version: "0.2.0",
  agent: { id: 4, name: "Asosiy qutisi" },
  server: "http://127.0.0.1:28000",
  device: "cuda",
  max_fps: 12,
  cameras: [
    { key: "nvr:1", name: "Kirish", online: true, enabled: true, w: 640, h: 360, fps: 8 },
    { key: "nvr:2", name: "Kassa 1", online: true, enabled: true, w: 640, h: 360, fps: 8 },
  ],
};

const CAMERAS = [
  { id: 11, key: "nvr:1", agent_id: 4 },
  { id: 12, key: "nvr:2", agent_id: 4 },
  { id: 21, key: "nvr:1", agent_id: 5 },
] as unknown as Camera[];

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const frame = (key: string, seq: number) =>
  encodeMessage({ key, seq, at: new Date().toISOString(), w: 640, h: 360, analysed: true, people: [{ track: 5, box: [0.1, 0.2, 0.1, 0.4], role: "customer", zone: null, age_s: 12 }] }, new Uint8Array([0xff, 0xd8, seq]));

let scope: EffectScope;
let urls = 0;
beforeEach(() => {
  scope = effectScope();
  urls = 0;
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => `blob:test/${++urls}`), revokeObjectURL: vi.fn() }));
});
afterEach(() => {
  scope.stop();
  vi.unstubAllGlobals();
});

function hub(transport: BoxTransport, allowed = true, onView?: (cameraId: number) => void): BoxDirect {
  return scope.run(() => createBoxDirect(CAMERAS, { transport, allowed, onView }))!;
}

describe("the box-direct hub", () => {
  it("asks the box who it is and maps only its own cameras", async () => {
    const box = fakeBox(HELLO);
    const direct = hub(box.transport);
    expect(direct.state.value).toBe("probing");
    await wait(10);
    expect(direct.state.value).toBe("ready");
    expect([...direct.keys.value]).toEqual([
      [11, "nvr:1"],
      [12, "nvr:2"],
    ]);
  });

  it("streams the wall at 6 a second and the focus at 12 (within the box's cap), wider", async () => {
    const box = fakeBox(HELLO);
    const direct = hub(box.transport);
    await wait(10);
    direct.subscribe("nvr:1", "wall", () => undefined);
    direct.subscribe("nvr:2", "focus", () => undefined);
    await wait(220);
    const byKeys = Object.fromEntries(box.streams.map((s) => [s.keys.join(","), s]));
    expect(byKeys["nvr:1"]).toMatchObject({ fps: 6, width: 480 });
    expect(byKeys["nvr:2"]).toMatchObject({ fps: 12, width: 960 });
    expect(box.streams).toHaveLength(2);
  });

  it("hands each frame to its camera's pictures, with the picture as a blob", async () => {
    const box = fakeBox(HELLO);
    const direct = hub(box.transport);
    await wait(10);
    const got: DirectFrame[] = [];
    direct.subscribe("nvr:1", "wall", (f) => got.push(f));
    await wait(220);
    const stream = box.streams[0]!;
    const bytes = new Uint8Array([...frame("nvr:1", 1), ...frame("nvr:1", 2)]);
    stream.push(bytes.subarray(0, 50));
    stream.push(bytes.subarray(50));
    stream.push(encodeMessage({ ping: true }));
    await wait(20);
    expect(got.map((f) => f.meta.seq)).toEqual([1, 2]);
    expect(got[1]!.src).toMatch(/^blob:/);
    expect(got[1]!.meta.people[0]!.age_s).toBe(12);
    expect(got[1]!.gap).not.toBeNull();
    expect(direct.latest("nvr:1")?.meta.seq).toBe(2);
    expect(direct.stats.frames).toBe(2);
  });

  it("tells the audit log once per camera when its pictures come straight from the box", async () => {
    const box = fakeBox(HELLO);
    const views: number[] = [];
    const direct = hub(box.transport, true, (id) => views.push(id));
    await wait(10);
    direct.subscribe("nvr:1", "wall", () => undefined);
    await wait(220);
    box.streams[0]!.push(new Uint8Array([...frame("nvr:1", 1), ...frame("nvr:1", 2), ...frame("nvr:1", 3)]));
    await wait(20);
    // Camera 11 is this box's nvr:1; camera 21 (the same key on another box) is not.
    expect(views).toEqual([11]);
  });

  it("stops the stream when nobody watches its cameras any more", async () => {
    const box = fakeBox(HELLO);
    const direct = hub(box.transport);
    await wait(10);
    const off = direct.subscribe("nvr:1", "wall", () => undefined);
    await wait(220);
    expect(box.streams[0]!.signal.aborted).toBe(false);
    off();
    await wait(220);
    expect(box.streams[0]!.signal.aborted).toBe(true);
  });

  it("gives the day's heat from the box", async () => {
    const direct = hub(fakeBox(HELLO).transport);
    await wait(10);
    expect((await direct.heat("nvr:1"))?.cells).toEqual([0, 3]);
  });

  it("stays out of the way when the box doesn't answer", async () => {
    const box = fakeBox(new Error("connection refused"));
    const direct = hub(box.transport);
    await wait(10);
    expect(direct.state.value).toBe("unavailable");
    expect(direct.keys.value.size).toBe(0);
    direct.subscribe("nvr:1", "wall", () => undefined);
    await wait(220);
    expect(box.streams).toHaveLength(0);
    expect(await direct.heat("nvr:1")).toBeNull();
  });

  it("never asks when it may not (a production page)", async () => {
    const box = fakeBox(HELLO);
    const direct = hub(box.transport, false);
    await wait(10);
    expect(direct.state.value).toBe("off");
    expect(box.transport.hello).not.toHaveBeenCalled();
  });

  it("ignores an unpaired box", async () => {
    const box = fakeBox({ ...HELLO, agent: null });
    const direct = hub(box.transport);
    await wait(10);
    expect(direct.state.value).toBe("unavailable");
    expect(direct.keys.value.size).toBe(0);
  });
});
