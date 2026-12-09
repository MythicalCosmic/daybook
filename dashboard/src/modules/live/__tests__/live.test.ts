// The registry first, as in the app: it is what loads every module's index.ts (see core/modules.ts).
import "@/core/modules";

import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { buildNav } from "@/core/nav";
import { mergeModuleMessages } from "@/i18n";
import { company, json } from "@/test/fixtures";
import { mountWithProviders, testApp } from "@/test/plugins";

import { liveKeys } from "../api";
import en from "../i18n/en.json";
import ru from "../i18n/ru.json";
import uz from "../i18n/uz.json";
import module from "../index";
import LivePage from "../pages/LivePage.vue";
import type { LivePayload } from "../types";
import { livePayload } from "./fixture";

interface Call {
  url: string;
}

function stub(payload: LivePayload | (() => Response)): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      calls.push({ url: input });
      if (input.includes("/live/")) return typeof payload === "function" ? payload() : json(payload);
      return json({ detail: "Not found." }, 404);
    }),
  );
  return calls;
}

beforeEach(() => {
  mergeModuleMessages("live", { en, ru, uz });
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

async function mountPage(payload: LivePayload | (() => Response) = livePayload(), path = "/c/1/live") {
  const calls = stub(payload);
  const app = await testApp(path);
  const result = mountWithProviders(LivePage, { plugins: app.plugins });
  await flushPromises();
  await flushPromises();
  return { ...result, calls, app };
}

const text = () => document.body.textContent ?? "";

describe("the module", () => {
  it("sits right after the overview, behind the Today page's permission, with a live dot", () => {
    expect(module).toMatchObject({ id: "live", group: "overview", order: 12, perm: "attendance.view", feature: "attendance", live: true });
    expect(module.routes[0]).toMatchObject({ path: "live", name: "live.board" });
    // Check-ins, tasks and readings, sales and branch hours refetch the day.
    expect(module.invalidates).toEqual(expect.arrayContaining(["attendance", "tasks", "sales", "companies.branches"]));
    const nav = buildNav([module], company());
    expect(nav[0]?.modules[0]).toMatchObject({ key: "live", live: true, path: "/c/1/live" });
  });

  it("keys a day by company, date and branch", () => {
    expect(liveKeys.day(1, { date: null, branch: null })).toEqual([1, "live", "today", "all"]);
    expect(liveKeys.day(1, { date: "2026-12-09", branch: 3 })).toEqual([1, "live", "2026-12-09", 3]);
  });

  it("has every text in Uzbek, Russian and English", () => {
    const keys = Object.keys(en).sort();
    expect(Object.keys(uz).sort()).toEqual(keys);
    expect(Object.keys(ru).sort()).toEqual(keys);
    expect(keys.every((key) => key.startsWith("live."))).toBe(true);
    expect(uz["live.title"]).toBe("Jonli");
    expect(ru["live.title"]).toBe("Онлайн");
  });
});

describe("the live page", () => {
  it("asks for today's day once and draws every branch with the people in it", async () => {
    const { calls } = await mountPage();
    expect(calls.filter((c) => c.url.includes("/live/"))).toHaveLength(1);
    expect(calls[0]!.url).toContain("/api/v1/owner/companies/1/live/");
    for (const name of ["Asosiy", "Chilonzor", "Ombor"]) expect(text()).toContain(name);
    // Present at 10:41: Dilnoza and Muslima (Asosiy), Bekzod (Chilonzor), Jasur (Ombor).
    for (const name of ["Dilnoza K.", "Muslima R.", "Bekzod E.", "Jasur T."]) expect(text()).toContain(name);
    // Sardor left at 10:15 and Nodira's night shift ended at 08:05: off the floor.
    const asosiy = document.querySelector(".room .floor")?.textContent ?? "";
    expect(asosiy).toContain("Dilnoza K.");
    expect(asosiy).not.toContain("Sardor A.");
    expect(document.querySelector(".live-pill")?.textContent).toContain("Live");
    // Malika is late for her 09:00 shift: an empty seat.
    expect(document.querySelector('[aria-label^="Malika Yusupova"]')).not.toBeNull();
  });

  it("shows the numbers of the moment and the feed, newest first", async () => {
    await mountPage();
    expect(text()).toContain("At work now");
    expect(text()).toContain("Overdue");
    const feed = [...document.querySelectorAll(".feed-item .feed-text")].map((el) => el.textContent);
    expect(feed[0]).toBe("Sardor A. left");
    expect(feed).toContain("Overdue: Muddati yaqin dorilarni ajratish");
    expect(feed).toContain("Muzlatgich 2: 9.4°, out of range");
  });

  it("switches to replay when the playhead moves, and comes back to live", async () => {
    const { wrapper } = await mountPage();
    const slider = wrapper.find('[role="slider"]');
    expect(slider.attributes("aria-valuetext")).toMatch(/^10:4\d$/);
    await slider.trigger("keydown", { key: "Home" });
    expect(slider.attributes("aria-valuetext")).toBe("07:00");
    expect(text()).toContain("As of 07:00");
    expect(document.querySelector(".live-pill")).toBeNull();
    // At 07:00 only the night pharmacist is in.
    expect(text()).toContain("Nodira X.");
    expect(text()).not.toContain("Dilnoza K.");
    await slider.trigger("keydown", { key: "ArrowRight" });
    expect(slider.attributes("aria-valuetext")).toBe("07:05");
    const back = wrapper.findAll("button").find((b) => b.text().includes("Back to live"))!;
    await back.trigger("click");
    expect(document.querySelector(".live-pill")).not.toBeNull();
  });

  it("answers the keyboard: Space plays, arrows step, Home and End jump", async () => {
    const { wrapper } = await mountPage();
    const key = async (k: string) => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true }));
      await flushPromises();
    };
    await key("ArrowLeft");
    expect(wrapper.find('[role="slider"]').attributes("aria-valuetext")).toMatch(/^10:3\d$/);
    await key("Home");
    expect(wrapper.find('[role="slider"]').attributes("aria-valuetext")).toBe("07:00");
    await key(" ");
    expect(wrapper.find('button[aria-label="Pause"]').exists()).toBe(true);
    await key(" ");
    expect(wrapper.find('button[aria-label="Play the day"]').exists()).toBe(true);
    await key("End");
    expect(document.querySelector(".live-pill")).not.toBeNull();
  });

  it("filters the feed to a room when its name is clicked", async () => {
    const { wrapper } = await mountPage();
    await wrapper.findAll("button.room-name").find((b) => b.text() === "Ombor")!.trigger("click");
    const feed = [...document.querySelectorAll(".feed-item .feed-text")].map((el) => el.textContent);
    expect(feed).toEqual(["Xona harorati: 21°", "Jasur T. arrived"]);
    expect(text()).toContain("Only Ombor");
  });

  it("draws nothing for the sections that are off", async () => {
    await mountPage(livePayload({ tasks: null, readings: null, sales: null }));
    expect(text()).toContain("At work now");
    expect(text()).not.toContain("Overdue");
    expect(text()).not.toContain("Storage");
    expect(text()).not.toContain("Sales");
    expect(document.querySelector(".task-bar")).toBeNull();
    expect(document.querySelector(".reading")).toBeNull();
  });

  it("explains what to connect when nothing is set up", async () => {
    await mountPage(livePayload({ branches: [], people: [], attendance: { expected: [], stays: [], absent: [] }, tasks: { items: [] }, readings: null, sales: null }));
    expect(text()).toContain("Nothing live yet");
    expect(document.querySelector('a[href="/c/1/faceid"]')).not.toBeNull();
    expect(document.querySelector('a[href="/c/1/tasks"]')).not.toBeNull();
  });

  it("opens another day on its busiest moment, ready to replay", async () => {
    const { calls } = await mountPage(livePayload({ is_today: false, now: "2026-12-11T09:00:00+05:00" }), "/c/1/live?date=2026-12-09");
    expect(calls[0]!.url).toContain("date=2026-12-09");
    expect(document.querySelector(".live-pill")).toBeNull();
    expect(text()).toContain("Back to live");
    // Four people are in from 08:55 (the earliest such moment on the 10-minute grid: 09:00).
    expect(text()).toContain("As of 09:00");
  });

  it("offers a retry when the day can't load", async () => {
    await mountPage(() => json({ detail: "Server error." }, 500));
    expect(text()).toContain("Try again");
  });

  it("fills the screen in TV mode, dark", async () => {
    await mountPage(livePayload(), "/c/1/live?tv=1");
    const root = document.querySelector(".live-tv-root");
    expect(root).not.toBeNull();
    expect(root?.getAttribute("data-theme")).toBe("dark");
    expect(root?.parentElement).toBe(document.body);
  });
});
