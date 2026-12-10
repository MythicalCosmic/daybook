/**
 * Box-direct's rules (docs/KOZ.md §12.1): the dashboard asks the box only from a loopback or
 * private address (or when switched on), uses it only for its own box's cameras, and asks for at
 * most 32 cameras per stream.
 */
import { describe, expect, it } from "vitest";

import { BOX_ORIGIN, backoffMs, boxSummary, directAllowed, directKeys, isLoopbackHost, isPrivateHost, parseHello, streamGroups, streamUrl } from "../lib/boxDirect";
import type { BoxHello } from "../types";

const hello = (agentId: number | null, keys: string[], extra: Partial<BoxHello> = {}): BoxHello => ({
  version: "0.2.0",
  agent: agentId === null ? null : { id: agentId, name: "Asosiy qutisi" },
  server: "http://127.0.0.1:28000",
  device: "cuda",
  max_fps: 12,
  cameras: keys.map((key) => ({ key, name: key, online: true, enabled: true, w: 640, h: 360, fps: 8 })),
  ...extra,
});

describe("where the dashboard may ask the box", () => {
  it("knows loopback addresses", () => {
    for (const host of ["127.0.0.1", "127.10.0.3", "localhost", "app.localhost", "[::1]", "::1"]) expect(isLoopbackHost(host)).toBe(true);
    for (const host of ["128.0.0.1", "144.91.81.29", "example.com", "localhost.example.com"]) expect(isLoopbackHost(host)).toBe(false);
  });

  it("knows private addresses", () => {
    for (const host of ["10.1.2.3", "172.16.0.1", "172.31.255.255", "192.168.0.142", "169.254.1.1", "kassa-pc.local", "fd12:3456::1"]) expect(isPrivateHost(host)).toBe(true);
    for (const host of ["172.32.0.1", "172.15.0.1", "192.169.0.1", "144.91.81.29", "144.91.81.29.nip.io", "8.8.8.8"]) expect(isPrivateHost(host)).toBe(false);
  });

  it("asks only from those, unless switched on or off", () => {
    expect(directAllowed("127.0.0.1", null)).toBe(true);
    expect(directAllowed("192.168.0.142", null)).toBe(true);
    // Production: never, so the browser never asks about the local network…
    expect(directAllowed("144.91.81.29.nip.io", null)).toBe(false);
    // …unless the owner switched it on for this browser.
    expect(directAllowed("144.91.81.29.nip.io", "1")).toBe(true);
    expect(directAllowed("127.0.0.1", "0")).toBe(false);
  });
});

describe("which cameras come from the box", () => {
  const cameras = [
    { id: 11, key: "nvr:1", agent_id: 4 },
    { id: 12, key: "nvr:2", agent_id: 4 },
    { id: 21, key: "nvr:1", agent_id: 5 },
    { id: 13, key: "nvr:9", agent_id: 4 },
  ];

  it("maps Daybook's cameras of this box to the box's keys", () => {
    expect([...directKeys(cameras, hello(4, ["nvr:1", "nvr:2", "nvr:3"]))]).toEqual([
      [11, "nvr:1"],
      [12, "nvr:2"],
    ]);
  });

  it("uses nothing from another company's box or an unpaired one", () => {
    expect(directKeys(cameras, hello(9, ["nvr:1"])).size).toBe(0);
    expect(directKeys(cameras, hello(null, ["nvr:1"])).size).toBe(0);
    expect(directKeys(cameras, null).size).toBe(0);
  });
});

describe("the stream", () => {
  it("has the contract's address", () => {
    const url = new URL(streamUrl(BOX_ORIGIN, ["nvr:1", "nvr:3"], 8, 640));
    expect(url.origin).toBe("http://127.0.0.1:8737");
    expect(url.pathname).toBe("/local/stream");
    expect(url.searchParams.get("keys")).toBe("nvr:1,nvr:3");
    expect(url.searchParams.get("fps")).toBe("8");
    expect(url.searchParams.get("width")).toBe("640");
    // Newer pictures between analyses, with the boxes moved along their tracks.
    expect(url.searchParams.get("predict")).toBe("1");
  });

  it("asks for at most 32 cameras per stream, in a stable order", () => {
    const keys = Array.from({ length: 40 }, (_, i) => `nvr:${i + 1}`);
    const groups = streamGroups([...keys].reverse());
    expect(groups.map((g) => g.length)).toEqual([32, 8]);
    expect(streamGroups(["b", "a", "a"])).toEqual([["a", "b"]]);
  });

  it("waits longer after each failed try, up to 30 s", () => {
    expect([0, 1, 2, 3, 9].map(backoffMs)).toEqual([1000, 2000, 5000, 10000, 30000]);
  });
});

describe("what the box says about itself", () => {
  it("sums up the chip: cameras, online, GPU or CPU, the analysed rate", () => {
    const summary = boxSummary(hello(4, ["nvr:1", "nvr:2"], { device: "cuda" }));
    expect(summary).toEqual({ cameras: 2, online: 2, device: "gpu", fps: 8 });
    expect(boxSummary(hello(4, ["nvr:1"], { device: "cpu" }))!.device).toBe("cpu");
    expect(boxSummary(hello(null, ["nvr:1"]))).toBeNull();
  });

  it("refuses an answer that isn't a box", () => {
    expect(() => parseHello({ hello: "world" })).toThrow();
    expect(() => parseHello(null)).toThrow();
    const parsed = parseHello({ version: 2, agent: { id: 4, name: "X" }, cameras: [{ key: "nvr:1" }, { nope: true }] });
    expect(parsed.cameras).toEqual([{ key: "nvr:1", name: "nvr:1", online: true, enabled: true, w: null, h: null, fps: null }]);
    expect(parsed.agent?.id).toBe(4);
  });
});
