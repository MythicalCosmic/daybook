/**
 * The box's health on the boxes list (docs/KOZ.md §6.8, §14.4, §14.5): why it last stopped and its
 * interruptions in plain words, the PC it runs on, a calm "what to check" when it is offline, and
 * what there is from a box older than 0.4.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mergeModuleMessages } from "@/i18n";
import { mountWithProviders, testApp } from "@/test/plugins";

import BoxCard from "../components/BoxCard.vue";
import en from "../i18n/en.json";
import { formatSpan } from "../lib/format";
import { adapterName, cpuName, gapLength, gigabytes, modelName, runningFor, silentSince, whyOf } from "../lib/health";
import type { Agent, AgentHealth } from "../types";

const NOW = Date.parse("2026-12-14T10:00:00Z");
const ago = (seconds: number) => new Date(NOW - seconds * 1000).toISOString();

const HEALTH: AgentHealth = {
  at: ago(4),
  up_s: 3 * 3600 + 12 * 60,
  worker_up_s: 2 * 3600,
  restarts: 1,
  last_exit: { at: ago(2 * 3600), why: "hang", detail: "analysis" },
  paused: [],
  ram_mb: 812,
  ram_free_mb: 2100,
  ram_total_mb: 12000,
  cpu_name: "11th Gen Intel(R) Core(TM) i5-1135G7 @ 2.40GHz",
  threads: 8,
  engine: "dml",
  adapter: "Intel(R) Iris(R) Xe Graphics",
  model: "yolox_s",
  precise: "yolox_m",
  measured: { yolox_tiny: 41, yolox_s: 13.1 },
  budget: 9.6,
  analysed: 5,
  decoding: 6,
  cameras: 25,
  os: "Windows 10 (19045)",
  background: true,
  awake: true,
};

const agent = (extra: Partial<Agent> = {}): Agent => ({
  id: 4,
  name: "Chilonzor qutisi",
  branch: { id: 1, name: "Chilonzor" },
  online: true,
  last_seen_at: ago(4),
  version: "0.4.0",
  host: { hostname: "KASSA-PC", os: "Windows 10" },
  paired: true,
  cameras: 25,
  created_at: ago(14 * 86_400),
  health: HEALTH,
  interruptions: [
    { from: ago(2 * 3600 + 3), to: ago(2 * 3600), why: "hang", detail: "analysis" },
    { from: ago(3 * 86_400), to: ago(2 * 86_400), why: "restarted", detail: "" },
    { from: ago(3 * 86_400 + 600), to: ago(3 * 86_400 + 60), why: "paused", detail: "" },
    { from: ago(5 * 86_400), to: ago(5 * 86_400 - 6), why: "crash", detail: "MemoryError" },
    { from: ago(9 * 86_400), to: ago(9 * 86_400 - 1740), why: "offline", detail: "" },
  ],
  ...extra,
});

beforeEach(() => {
  vi.useFakeTimers({ now: NOW, toFake: ["Date"] });
  mergeModuleMessages("vision", { en });
});
afterEach(() => vi.useRealTimers());

async function mount(box: Agent) {
  const app = await testApp("/c/1/vision/cameras");
  return mountWithProviders(BoxCard, { props: { agent: box }, plugins: app.plugins }).wrapper;
}

describe("a box's health", () => {
  it("says how long it has run, why it last stopped and its last interruptions, in words", async () => {
    const wrapper = await mount(agent());
    expect(wrapper.find("[data-status]").text()).toBe("Online");
    expect(wrapper.find('[data-fact="running"]').text()).toContain("3 h 12 min");
    expect(wrapper.find('[data-fact="version"]').text()).toContain("0.4.0");
    expect(wrapper.find('[data-fact="restarts"]').text()).toContain("1");
    expect(wrapper.find('[data-fact="cameras"]').text()).toContain("5 of 25");
    expect(wrapper.find("[data-last-stop]").text()).toContain("Last stop: Ko‘z froze and was restarted (analysis)");
    const gaps = wrapper.findAll("[data-gaps] li");
    expect(gaps.map((gap) => gap.attributes("data-why"))).toEqual(["hang", "restarted", "paused"]);
    expect(gaps[1]!.text()).toContain("The PC restarted: a power cut, a reset or an update");
    expect(gaps[1]!.text()).toContain("1 d");
    expect(gaps[2]!.text()).toContain("The PC went to sleep");
    expect(gaps[2]!.text()).toContain("9 min");
    await wrapper.find("[data-gaps] button").trigger("click");
    expect(wrapper.findAll("[data-gaps] li")).toHaveLength(5);
    expect(wrapper.find('[data-why="crash"]').text()).toContain("Ko‘z stopped with an error (MemoryError)");
    expect(wrapper.find("[data-check]").exists()).toBe(false);
    wrapper.unmount();
  });

  it("describes the PC: processor, memory, what detection runs on, the models and the streams", async () => {
    const wrapper = await mount(agent());
    const row = (key: string) => wrapper.find(`[data-row="${key}"]`).text();
    expect(row("cpu")).toBe("11th Gen Intel Core i5-1135G78 threads");
    expect(row("memory")).toBe("2.1 GB free of 11.7 GB");
    expect(row("engine")).toBe("On the graphics card (DirectML)Intel Iris Xe Graphics");
    expect(row("models")).toBe("YOLOX-s; YOLOX-m at the counters");
    expect(row("streams")).toBe("6 open now");
    expect(row("system")).toBe("Windows 10 (19045) · in the background");
    wrapper.unmount();
  });

  it("says calmly what to check when the box has gone quiet", async () => {
    const wrapper = await mount(
      agent({
        online: false,
        last_seen_at: ago(40 * 60),
        health: { ...HEALTH, at: ago(40 * 60) },
        interruptions: [{ from: ago(40 * 60), to: null, why: "offline", detail: "" }, ...agent().interruptions!],
      }),
    );
    expect(wrapper.find("[data-status]").text()).toMatch(/^Offline since \d\d:\d\d$/);
    const check = wrapper.find("[data-check]");
    expect(check.text()).toMatch(/No word from this box since \d\d:\d\d \(40 min ago\)/);
    expect(check.findAll("li").map((step) => step.text().slice(1))).toEqual([
      "Is the PC on and awake? Sleep or a closed laptop lid stops Ko‘z.",
      "Is Ko‘z running? On that PC open “Ko‘z holati” from the Start menu.",
      "If it is stuck, restart it with “Ko‘zni qayta ishga tushirish”.",
      "Does the pharmacy have internet?",
    ]);
    // The gap still open says so; how long it ran isn't carried on while it's silent.
    expect(wrapper.find('[data-why="offline"]').text()).toMatch(/since \d\d:\d\d, still going · 40 min/);
    expect(wrapper.find('[data-fact="running"]').exists()).toBe(false);
    wrapper.unmount();
  });

  it("shows what there is from a box older than 0.4", async () => {
    const wrapper = await mount(agent({ version: "0.3.0", health: null, interruptions: [] }));
    expect(wrapper.findAll("[data-fact]").map((fact) => fact.attributes("data-fact"))).toEqual(["version", "cameras"]);
    expect(wrapper.find("[data-last-stop]").exists()).toBe(false);
    expect(wrapper.find("[data-gaps]").text()).toContain("None so far.");
    expect(wrapper.find("[data-no-health]").text()).toBe("This box doesn’t report on itself yet: Ko‘z 0.4 on its PC adds it.");
    wrapper.unmount();
  });
});

describe("reading the box's words", () => {
  it("names the PC's parts as people know them", () => {
    expect(cpuName("Intel(R) Core(TM) i3-10110U CPU @ 2.10GHz")).toBe("Intel Core i3-10110U");
    expect(cpuName("AMD Ryzen 5 5500U with Radeon Graphics")).toBe("AMD Ryzen 5 5500U with Radeon Graphics");
    expect(cpuName("")).toBeNull();
    expect(adapterName("Intel(R) Iris(R) Xe Graphics")).toBe("Intel Iris Xe Graphics");
    expect(modelName("yolox_tiny")).toBe("YOLOX-tiny");
    expect(modelName("other-model")).toBe("other-model");
    expect(gigabytes(12000)).toBe(11.7);
    expect(gigabytes(null)).toBeNull();
  });

  it("takes a word it doesn't know for an unknown stop", () => {
    expect(whyOf("paused")).toBe("paused");
    expect(whyOf("exploded")).toBe("unknown");
    expect(whyOf(null)).toBe("unknown");
  });

  it("counts time from the box's report on to now only while it is online", () => {
    expect(runningFor(agent(), NOW)).toBe(3 * 3600 + 12 * 60 + 4);
    expect(runningFor(agent({ online: false }), NOW)).toBe(3 * 3600 + 12 * 60);
    expect(runningFor(agent({ health: null }), NOW)).toBeNull();
    expect(silentSince(agent())).toBeNull();
    expect(silentSince(agent({ online: false, interruptions: [] }))).toBe(NOW - 4000);
    expect(gapLength({ from: ago(60), to: null, why: "offline", detail: "" }, NOW)).toBe(60);
  });

  it("says a long stretch in days and hours", () => {
    expect(formatSpan(6, "en")).toBe("6 s");
    expect(formatSpan(570, "en")).toBe("9 min 30 s");
    expect(formatSpan(86_400 + 19 * 3600 + 120, "uz")).toBe("1 kun 19 soat");
    expect(formatSpan(2 * 86_400, "ru")).toBe("2 д");
  });
});
