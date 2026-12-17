/**
 * The zone editor on its stage (docs/KOZ.md §4), as found driving it in a real browser: the stage
 * takes the snapshot's own shape (many NVRs report no size; a D1 picture is 704×576), only the
 * selected zone's corners can be grabbed, a press starts no text selection (a second drag was
 * cancelled by the browser's own drag), Finish and Cancel sit under the picture, and "New picture"
 * waits for the new one.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, reactive } from "vue";

import { toasts } from "@/components/useToast";
import { mergeModuleMessages } from "@/i18n";
import { json } from "@/test/fixtures";
import { mountWithProviders, testApp } from "@/test/plugins";

import ZoneEditor from "../components/ZoneEditor.vue";
import en from "../i18n/en.json";
import { useSnapshotRefresh } from "../lib/useSnapshotRefresh";
import type { Camera, Zone } from "../types";

const QUEUE: Zone = { id: "q1", kind: "queue", points: [[0.1, 0.5], [0.5, 0.5], [0.5, 0.9], [0.1, 0.9]] };
const STAFF: Zone = { id: "s1", kind: "staff", points: [[0.6, 0.1], [0.9, 0.1], [0.9, 0.4], [0.6, 0.4]] };

const camera = (extra: Partial<Camera> = {}): Camera => ({
  id: 13,
  key: "nvr:3",
  name: "Savdo zali",
  role: "counter",
  enabled: true,
  branch: { id: 1, name: "Chilonzor" },
  agent_id: 4,
  source: "nvr",
  channel: 3,
  w: null,
  h: null,
  online: true,
  last_seen_at: null,
  zones: [QUEUE, STAFF],
  register: null,
  snapshot_url: "data:image/jpeg;base64,/9j/4AAQ",
  snapshot_at: new Date(Date.now() - 9 * 60_000).toISOString(),
  ...extra,
});

/** The stage on screen: 1000 px wide, as tall as the shape says. */
const W = 1000;
let H = 562.5;

beforeEach(() => {
  mergeModuleMessages("vision", { en });
  H = 562.5;
  vi.spyOn(SVGElement.prototype, "getBoundingClientRect").mockImplementation(() => ({ left: 0, top: 0, x: 0, y: 0, width: W, height: H, right: W, bottom: H, toJSON: () => ({}) }) as DOMRect);
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => json({})),
  );
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  toasts.splice(0);
});

async function mount(cam = camera()) {
  const app = await testApp("/c/1/vision/cameras/13/zones");
  const { wrapper } = mountWithProviders(ZoneEditor, { props: { camera: cam }, plugins: app.plugins });
  const svg = wrapper.find("[data-stage] svg");
  /** A pointer event at a normalized point of the stage. */
  const pointer = async (type: string, [x, y]: [number, number]) => {
    const event = new PointerEvent(type, { clientX: x * W, clientY: y * H, button: 0, buttons: type === "pointerup" ? 0 : 1, pointerId: 1, pointerType: "mouse", bubbles: true, cancelable: true });
    svg.element.dispatchEvent(event);
    await wrapper.vm.$nextTick();
    return event;
  };
  const points = (id: string) =>
    wrapper
      .find(`g[data-zone="${id}"] polygon`)
      .attributes("points")!
      .split(" ")
      .map((pair) => pair.split(",").map(Number));
  return { wrapper, svg, pointer, points };
}

describe("the zone editor's stage", () => {
  it("takes the snapshot's own shape when the camera's size is unknown", async () => {
    const { wrapper } = await mount();
    const stage = wrapper.find("[data-stage]");
    expect(stage.attributes("style")).toContain("aspect-ratio: 1.7777");
    const img = stage.find("img").element as HTMLImageElement;
    Object.defineProperty(img, "naturalWidth", { value: 704 });
    Object.defineProperty(img, "naturalHeight", { value: 576 });
    img.dispatchEvent(new Event("load"));
    await wrapper.vm.$nextTick();
    expect(stage.attributes("style")).toContain("aspect-ratio: 1.2222");
    // Never taller than the screen leaves for it.
    expect(stage.attributes("style")).toMatch(/width: min\(100%, .*1\.2222.*100dvh - 15rem/);
    wrapper.unmount();
  });

  it("grabs only the selected zone's corners; a press near another zone's corner selects that zone", async () => {
    const { wrapper, pointer, points } = await mount();
    // Nothing selected: a press on the staff zone's corner takes the whole zone, its shape kept
    // (its corners aren't drawn, so none of them is grabbed alone).
    await pointer("pointerdown", [0.6, 0.1]);
    await pointer("pointermove", [0.65, 0.2]);
    await pointer("pointerup", [0.65, 0.2]);
    expect(wrapper.find('g[data-zone="s1"]').attributes("data-selected")).toBeDefined();
    expect(points("s1")).toEqual([[650, 112.5], [950, 112.5], [950, 281.25], [650, 281.25]]);
    // Selected, its corner follows the pointer alone.
    await pointer("pointerdown", [0.65, 0.2]);
    await pointer("pointermove", [0.62, 0.15]);
    await pointer("pointermove", [0.6, 0.1]);
    await pointer("pointerup", [0.6, 0.1]);
    expect(points("s1")).toEqual([[600, 56.25], [950, 112.5], [950, 281.25], [650, 281.25]]);
    // The queue zone's corners can't be grabbed while the staff zone is selected.
    await pointer("pointerdown", [0.5, 0.9]);
    await pointer("pointermove", [0.55, 0.95]);
    await pointer("pointerup", [0.55, 0.95]);
    expect(wrapper.find('g[data-zone="q1"]').attributes("data-selected")).toBeDefined();
    expect(points("q1")).toEqual([[150, 309.375], [550, 309.375], [550, 534.375], [150, 534.375]]);
    wrapper.unmount();
  });

  it("starts no text selection and keeps the keys: the stage takes the focus", async () => {
    const { wrapper, pointer } = await mount();
    const down = await pointer("pointerdown", [0.3, 0.7]);
    await pointer("pointerup", [0.3, 0.7]);
    expect(down.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(wrapper.find("[data-stage]").element);
    wrapper.unmount();
  });

  it("puts Finish and Cancel under the picture while drawing", async () => {
    const { wrapper, pointer } = await mount(camera({ zones: [] }));
    await wrapper.find('[data-tool="floor"]').trigger("click");
    for (const point of [[0.1, 0.1], [0.4, 0.1], [0.4, 0.4]] as Array<[number, number]>) {
      await pointer("pointerdown", point);
      await pointer("pointerup", point);
    }
    const bar = wrapper.find("[data-drawing-bar]");
    expect(bar.exists()).toBe(true);
    expect(wrapper.find("[data-stage]").find("[data-drawing-bar]").exists()).toBe(false);
    await bar.find("[data-finish]").trigger("click");
    expect(wrapper.find('g[data-zone="f1"]').exists()).toBe(true);
    wrapper.unmount();
  });

  it("says when the picture was taken", async () => {
    const { wrapper } = await mount();
    expect(wrapper.find("[data-snapshot-time]").text()).toBe("Picture: 9 min ago");
    wrapper.unmount();
  });
});

describe("a new picture", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  async function asker(snapshotAt: string | null) {
    const app = await testApp("/c/1/vision/cameras");
    const cam = reactive(camera({ snapshot_at: snapshotAt }));
    const asks: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string, init?: RequestInit) => {
        if (init?.method === "POST") asks.push(String(input));
        return new Response(null, { status: 202 });
      }),
    );
    let snapshot!: ReturnType<typeof useSnapshotRefresh>;
    const Probe = defineComponent({
      setup() {
        snapshot = useSnapshotRefresh(() => cam);
        return () => h("div");
      },
    });
    const { wrapper } = mountWithProviders(Probe, { plugins: app.plugins });
    return { cam, asks, snapshot, wrapper };
  }

  it("asks the box, waits for the new one, and says it came", async () => {
    const { cam, asks, snapshot, wrapper } = await asker("2026-12-18T09:00:00Z");
    await snapshot.ask();
    expect(asks).toEqual(["/api/v1/owner/companies/1/vision/cameras/13/snapshot/"]);
    expect(snapshot.waiting.value).toBe(true);
    await vi.advanceTimersByTimeAsync(4_000);
    expect(snapshot.waiting.value).toBe(true);
    cam.snapshot_at = "2026-12-18T09:00:06Z";
    await vi.advanceTimersByTimeAsync(0);
    expect(snapshot.waiting.value).toBe(false);
    expect(toasts.map((toast) => toast.title)).toEqual(["New picture"]);
    wrapper.unmount();
  });

  it("stops waiting after 45 s and says it will still come", async () => {
    const { snapshot, wrapper } = await asker(null);
    await snapshot.ask();
    await vi.advanceTimersByTimeAsync(46_000);
    expect(snapshot.waiting.value).toBe(false);
    expect(toasts.map((toast) => toast.title)).toEqual(["The box hasn’t sent the new picture yet. It will come within 10 minutes."]);
    wrapper.unmount();
  });
});
