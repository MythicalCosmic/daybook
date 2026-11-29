/**
 * Fixture mode only: a fake Ko‘z box on this PC (docs/KOZ.md §12), so the whole box-direct path
 * (hello, the binary stream, the heat layer) runs without the agent. It streams the fixture
 * world's drawn pharmacy: each frame is drawn, encoded as JPEG and framed exactly as the box writes
 * it, then handed over in uneven chunks the way `fetch()` does. Drawing costs the page's own main
 * thread, so the fake keeps to about 80 pictures a second in all; a real box streams 8 a second
 * for every camera. `localStorage["koz.direct"] = "0"` turns it off (relay only).
 */
import { useCompanyStore } from "@/stores/company";

import { encodeMessage } from "../lib/boxStream";
import type { BoxTransport } from "../lib/useBoxDirect";
import type { BoxHello, HeatGrid } from "../types";
import { cyclePosition } from "./clock";
import { H, W, drawScene } from "./draw";
import { bodiesAt, framePeople } from "./sim";
import { site, worldFor, type World } from "./world";

const GW = 48;
const GH = 27;
const BUDGET_PER_S = 80;

const heat = new Map<string, Float32Array>();
const firstSeen = new Map<string, number>();
const counts = new Map<string, { entered: number; exited: number; tracks: Set<number> }>();
const since = (() => {
  const day = new Date();
  day.setHours(0, 0, 0, 0);
  return day.toISOString();
})();
let seq = 0;

function world(): World {
  const store = useCompanyStore();
  return worldFor(store.currentId ?? 0);
}

function camerasOfBox(w: World) {
  const agent = w.agents.find((a) => a.online && a.paired);
  return { agent, cameras: agent ? w.cameras.filter((c) => c.agent_id === agent.id) : [] };
}

function addHeat(key: string, people: { box: [number, number, number, number] }[]): void {
  let grid = heat.get(key);
  if (!grid) heat.set(key, (grid = new Float32Array(GW * GH)));
  for (const { box } of people) {
    const x = Math.min(GW - 1, Math.max(0, Math.floor((box[0] + box[2] / 2) * GW)));
    const y = Math.min(GH - 1, Math.max(0, Math.floor(Math.min(0.999, box[1] + box[3]) * GH)));
    grid[y * GW + x]! += 1;
  }
}

function countLine(key: string, tracks: number[]): { entered: number; exited: number } {
  let c = counts.get(key);
  if (!c) counts.set(key, (c = { entered: 0, exited: 0, tracks: new Set() }));
  const now = new Set(tracks);
  for (const track of now) if (!c.tracks.has(track)) c.entered++;
  for (const track of c.tracks) if (!now.has(track)) c.exited++;
  c.tracks = now;
  return { entered: c.entered, exited: c.exited };
}

const outputs = new Map<string, HTMLCanvasElement>();

async function render(key: string, width: number): Promise<{ meta: object; jpeg: Uint8Array } | null> {
  const w = world();
  const cam = w.cameras.find((c) => c.key === key);
  if (!cam || !cam.online) return null;
  const where = site(cam.variant);
  const scene = where.scenes[cam.scene];
  const { t, cycle } = cyclePosition(where.offset + (cam.id % 7) * 23);
  const bodies = bodiesAt(scene, t);
  const drawn = drawScene({ kind: cam.scene, variant: cam.variant, bodies, zones: cam.zones });
  const outW = Math.min(W, Math.max(320, Math.round(width)));
  const outH = Math.round((outW * H) / W);
  let out = outputs.get(key);
  if (!out) outputs.set(key, (out = document.createElement("canvas")));
  if (out.width !== outW) out.width = outW;
  if (out.height !== outH) out.height = outH;
  out.getContext("2d")!.drawImage(drawn, 0, 0, outW, outH);
  const people = cam.enabled ? framePeople({ ...scene, zones: cam.zones }, bodies, cycle) : [];
  const now = Date.now();
  const withAge = people.map((person) => {
    const id = `${key}|${person.track}`;
    if (!firstSeen.has(id)) firstSeen.set(id, now);
    return { ...person, age_s: Math.floor((now - firstSeen.get(id)!) / 1000), score: 0.9 };
  });
  addHeat(key, withAge);
  const line = cam.role === "entrance" ? countLine(key, people.map((p) => p.track)) : null;
  const blob = await new Promise<Blob | null>((resolve) => out!.toBlob(resolve, "image/jpeg", 0.74));
  if (!blob) return null;
  const jpeg = new Uint8Array(await blob.arrayBuffer());
  const meta = {
    key,
    seq: ++seq,
    at: new Date().toISOString(),
    w: outW,
    h: outH,
    analysed: cam.enabled,
    fps: cam.enabled ? 8 : 0,
    queue: withAge.filter((p) => p.wait_s !== null && p.wait_s !== undefined).length,
    staff: withAge.filter((p) => p.role === "staff").length,
    entered_today: line?.entered ?? null,
    exited_today: line?.exited ?? null,
    people: withAge,
  };
  return { meta, jpeg };
}

export function fixtureTransport(): BoxTransport {
  return {
    async hello(): Promise<BoxHello> {
      const w = world();
      const { agent, cameras } = camerasOfBox(w);
      return {
        version: "0.2.0 (fixture)",
        agent: agent ? { id: agent.id, name: agent.name, branch: agent.branch } : null,
        server: location.origin,
        detector: "yolox-s",
        device: "cuda",
        max_fps: 15,
        cameras: cameras.map((c) => ({ key: c.key, name: c.name, online: c.online, enabled: c.enabled, w: W, h: H, fps: c.enabled ? 8 : null })),
      };
    },
    async stream(keys, fps, width, signal) {
      const perKey = Math.max(1, Math.min(fps, BUDGET_PER_S / Math.max(1, keys.length)));
      let timer: ReturnType<typeof setTimeout> | undefined;
      let index = 0;
      return new ReadableStream<Uint8Array>({
        start(controller) {
          const stop = () => {
            clearTimeout(timer);
            try {
              controller.close();
            } catch {
              // closed already
            }
          };
          signal.addEventListener("abort", stop, { once: true });
          const ping = () => controller.enqueue(encodeMessage({ ping: true, at: new Date().toISOString() }));
          const tick = async () => {
            if (signal.aborted) return;
            const started = performance.now();
            // One camera per tick, taking turns, so the fake's own drawing stays smooth.
            const key = keys[index++ % keys.length]!;
            const frame = await render(key, width).catch(() => null);
            if (signal.aborted) return;
            if (frame) {
              const bytes = encodeMessage(frame.meta, frame.jpeg);
              // Uneven chunks, like a real body: the parser must put them back together.
              const cut = Math.max(1, Math.floor(bytes.length * (0.2 + Math.random() * 0.6)));
              controller.enqueue(bytes.subarray(0, cut));
              controller.enqueue(bytes.subarray(cut));
            } else ping();
            const period = 1000 / (perKey * keys.length);
            timer = setTimeout(() => void tick(), Math.max(4, period - (performance.now() - started)));
          };
          ping();
          void tick();
        },
        cancel() {
          clearTimeout(timer);
        },
      });
    },
    async heat(key): Promise<HeatGrid> {
      const grid = heat.get(key) ?? new Float32Array(GW * GH);
      const cells = Array.from(grid, (v) => Math.round(v));
      return { key, since, gw: GW, gh: GH, max: Math.max(0, ...cells), cells };
    },
  };
}
