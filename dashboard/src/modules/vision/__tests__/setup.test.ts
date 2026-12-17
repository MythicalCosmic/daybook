/**
 * Setting a pharmacy up in minutes (docs/KOZ.md §4, §6.4): roles read from the cameras' names as
 * the server reads them, each camera's next step with its button, the four steps of the guide, and
 * "Roles from names" posting `cameras/suggest-roles/` and saying what changed.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { toasts } from "@/components/useToast";
import { mergeModuleMessages } from "@/i18n";
import { json } from "@/test/fixtures";
import { mountWithProviders, testApp } from "@/test/plugins";

import CameraCard from "../components/CameraCard.vue";
import en from "../i18n/en.json";
import { suggestRole, suggestedRoles } from "../lib/roles";
import { DEFAULT_RULES } from "../lib/rules";
import { cameraNext, setupOf } from "../lib/setup";
import CamerasPage from "../pages/CamerasPage.vue";
import type { Camera, CameraRole, Zone } from "../types";

const QUEUE: Zone = { id: "q1", kind: "queue", points: [[0.1, 0.5], [0.6, 0.5], [0.6, 0.9]] };
const STAFF: Zone = { id: "s1", kind: "staff", points: [[0.1, 0.1], [0.6, 0.1], [0.6, 0.4]] };
const LINE: Zone = { id: "l1", kind: "line", points: [[0.1, 0.6], [0.9, 0.6]], in: "left" };

let nextId = 1;
const camera = (name: string, role: CameraRole = "other", extra: Partial<Camera> = {}): Camera => ({
  id: nextId++,
  key: `nvr:${nextId}`,
  name,
  role,
  enabled: false,
  branch: { id: 1, name: "Chilonzor" },
  agent_id: 4,
  source: "nvr",
  channel: nextId,
  w: null,
  h: null,
  online: true,
  last_seen_at: null,
  zones: [],
  register: null,
  snapshot_url: null,
  snapshot_at: null,
  ...extra,
});

beforeEach(() => mergeModuleMessages("vision", { en }));

describe("roles from names", () => {
  it("reads Uzbek, Russian and English names as the server does, the storeroom first", () => {
    const cases: Array<[string, CameraRole]> = [
      ["kassa 2", "counter"],
      ["Kassa2", "counter"],
      ["Касса 1", "counter"],
      ["KIRISH", "entrance"],
      ["Вход", "entrance"],
      ["Front door", "entrance"],
      ["Savdo zali", "floor"],
      ["Зал", "floor"],
      ["Sklad", "storeroom"],
      ["sklad kirish", "storeroom"],
      ["Kirish sklad", "storeroom"],
      ["Склад", "storeroom"],
      ["Storage room", "storeroom"],
      ["Store front", "other"],
      ["IPCamera 05", "other"],
      ["Retsept bo‘limi", "other"],
    ];
    expect(cases.map(([name]) => [name, suggestRole(name)])).toEqual(cases);
  });

  it("suggests only for cameras still without a role", () => {
    const list = [camera("kassa 1"), camera("kassa 2", "floor"), camera("IPCamera 05")];
    expect(suggestedRoles(list).map(({ camera: c, role }) => [c.name, role])).toEqual([["kassa 1", "counter"]]);
  });
});

describe("a camera's next step", () => {
  it("is its role, then its zones, then its switch", () => {
    expect(cameraNext(camera("kassa 1"))).toEqual({ kind: "role", suggested: "counter" });
    expect(cameraNext(camera("IPCamera 05"))).toEqual({ kind: "role", suggested: null });
    expect(cameraNext(camera("Kassa 1", "counter"))).toEqual({ kind: "zones", zones: ["queue", "staff"] });
    expect(cameraNext(camera("Kassa 1", "counter", { zones: [QUEUE] }))).toEqual({ kind: "zones", zones: ["staff"] });
    expect(cameraNext(camera("Kirish", "entrance"))).toEqual({ kind: "zones", zones: ["line"] });
    expect(cameraNext(camera("Kirish", "entrance", { zones: [LINE] }))).toEqual({ kind: "enable" });
    expect(cameraNext(camera("Kirish", "entrance", { zones: [LINE], enabled: true }))).toBeNull();
    // A storeroom shows pictures only: nothing to turn on.
    expect(cameraNext(camera("Sklad", "storeroom"))).toBeNull();
  });

  it("is said on the camera's card with the button that does it", async () => {
    const patches: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_input: string, init?: RequestInit) => {
        if (init?.method === "PATCH") patches.push(JSON.parse(String(init.body)));
        return json({});
      }),
    );
    const app = await testApp("/c/1/vision/cameras");
    const { wrapper } = mountWithProviders(CameraCard, { props: { camera: camera("kassa 1"), registers: null }, plugins: app.plugins });
    const next = wrapper.find("[data-next]");
    expect(next.attributes("data-next")).toBe("role");
    expect(next.text()).toContain("Its name says: Counter");
    await next.find("button").trigger("click");
    await vi.waitFor(() => expect(patches).toEqual([{ role: "counter" }]));
    wrapper.unmount();

    const counter = mountWithProviders(CameraCard, { props: { camera: camera("Kassa 1", "counter"), registers: null }, plugins: app.plugins }).wrapper;
    expect(counter.find("[data-next]").text()).toContain("Draw the queue and the counter zones");
    expect(counter.find("[data-next] a").attributes("href")).toMatch(/\/vision\/cameras\/\d+\/zones$/);
    counter.unmount();
    vi.unstubAllGlobals();
  });
});

describe("the setup guide", () => {
  it("walks a fresh pharmacy through roles, switches, zones and the uniform", () => {
    const fresh = [camera("kassa 1"), camera("KIRISH"), camera("Savdo zali"), camera("Sklad"), camera("IPCamera 05")];
    let setup = setupOf(fresh, DEFAULT_RULES);
    expect(setup.steps.map((step) => [step.id, step.done])).toEqual([
      ["roles", false],
      ["enable", false],
      ["zones", false],
      ["uniform", false],
    ]);
    expect(setup.suggestions).toHaveLength(4);

    const named = fresh.map((c) => ({ ...c, role: suggestRole(c.name) }));
    setup = setupOf(named, DEFAULT_RULES);
    expect(setup.steps.find((step) => step.id === "roles")!.done).toBe(true);
    // Counter, entrance and floor count; the storeroom and the unnamed one don't need turning on.
    expect(setup.off.map((c) => c.name)).toEqual(["kassa 1", "KIRISH", "Savdo zali"]);
    expect(setup.zones.map((c) => c.name)).toEqual(["kassa 1", "KIRISH"]);
    const ready = named.map((c) => ({ ...c, enabled: c.role !== "storeroom" && c.role !== "other", zones: c.role === "counter" ? [QUEUE, STAFF] : c.role === "entrance" ? [LINE] : [] }));
    // The uniform is optional: the guide is done without it, and counts it once it is set.
    setup = setupOf(ready, DEFAULT_RULES);
    expect(setup.complete).toBe(true);
    expect(setup.done).toBe(3);
    setup = setupOf(ready, { ...DEFAULT_RULES, staff_uniform: "white" });
    expect(setup.done).toBe(4);
  });

  it("sets the roles from the names in one click and says what changed", async () => {
    let cameras = [camera("kassa 1"), camera("KIRISH"), camera("IPCamera 05")];
    const posts: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/vision/cameras/suggest-roles/") && init?.method === "POST") {
          posts.push(url);
          const changed = suggestedRoles(cameras).map(({ camera: c, role }) => ({ id: c.id, name: c.name, role }));
          cameras = cameras.map((c) => ({ ...c, role: suggestRole(c.name) === "other" ? c.role : suggestRole(c.name) }));
          return json({ changed });
        }
        if (url.includes("/vision/cameras/")) return json(cameras);
        if (url.includes("/vision/agents/")) return json([]);
        if (url.includes("/vision/settings/")) return json(DEFAULT_RULES);
        return json([]);
      }),
    );
    const app = await testApp("/c/1/vision/cameras");
    const { wrapper } = mountWithProviders(CamerasPage, { plugins: app.plugins });
    await vi.waitFor(() => expect(wrapper.find("[data-suggest]").exists()).toBe(true), { timeout: 4000 });
    expect(wrapper.find('[data-step="roles"]').text()).toContain("Ko‘z can read it from the names of 2 cameras");
    toasts.splice(0);
    await wrapper.find("[data-suggest]").trigger("click");
    await vi.waitFor(() => expect(toasts.length).toBeGreaterThan(0));
    expect(posts).toHaveLength(1);
    expect(toasts[0]).toMatchObject({ title: "2 cameras got their role from their name", description: "kassa 1 → Counter, KIRISH → Entrance" });
    await vi.waitFor(() => expect(wrapper.find('[data-step="roles"]').attributes("data-done")).toBeDefined());
    wrapper.unmount();
    vi.unstubAllGlobals();
  });
});

afterEach(() => {
  toasts.splice(0);
});
