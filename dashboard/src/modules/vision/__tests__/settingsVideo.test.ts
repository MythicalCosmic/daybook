/**
 * The live video's upload on Ko‘z › Settings (docs/KOZ.md §6.7, §13.2): offered as 1 to 32 Mbit/s,
 * saying what each carries at once (the camera in focus costs 1 Mbit/s, a small video 0.3), saved
 * in kbit/s, and a value set some other way kept among the choices.
 */
import type { VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mergeModuleMessages } from "@/i18n";
import { json } from "@/test/fixtures";
import { mountWithProviders, testApp } from "@/test/plugins";

import en from "../i18n/en.json";
import { DEFAULT_RULES } from "../lib/rules";
import SettingsPage from "../pages/SettingsPage.vue";
import type { VisionSettings } from "../types";

let saved: VisionSettings;
let patches: Array<Partial<VisionSettings>>;

beforeEach(() => {
  mergeModuleMessages("vision", { en });
  saved = { ...DEFAULT_RULES };
  patches = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init?: RequestInit) => {
      if (!String(input).includes("/vision/settings/")) return json({ detail: "Not found." }, 404);
      if (init?.method === "PATCH") {
        const body = JSON.parse(String(init.body)) as Partial<VisionSettings>;
        patches.push(body);
        saved = { ...saved, ...body };
      }
      return json(saved);
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

async function render() {
  const app = await testApp("/c/1/vision/settings");
  const { wrapper } = mountWithProviders(SettingsPage, { plugins: app.plugins });
  await vi.waitFor(() => expect(wrapper.find("[data-kbps]").exists()).toBe(true), { timeout: 4000 });
  return wrapper;
}

const choices = (wrapper: VueWrapper) => wrapper.findAll('[data-kbps] [role="radio"]');
const chosen = (wrapper: VueWrapper) => wrapper.find('[data-kbps] [role="radio"][data-state="checked"]').text();
const fits = (wrapper: VueWrapper) => wrapper.find("[data-kbps-fits]").text();

describe("the live video's upload", () => {
  it("is a choice of 1 to 32 Mbit/s that says what it carries, saved in kbit/s", async () => {
    const wrapper = await render();
    expect(wrapper.find('[data-setting="video_kbps"]').text()).toContain("How much of the pharmacy’s internet upload live video may use");
    expect(choices(wrapper).map((choice) => choice.text())).toEqual(["1", "2", "4", "8", "16", "32"]);
    expect(chosen(wrapper)).toBe("4");
    expect(fits(wrapper)).toBe("Enough for the camera in focus and 10 small videos at once");
    await choices(wrapper)[0]!.trigger("click");
    expect(fits(wrapper)).toBe("Enough for the camera in focus only");
    await choices(wrapper)[3]!.trigger("click");
    expect(fits(wrapper)).toBe("Enough for the camera in focus and 23 small videos at once");
    await wrapper.findAll("button").find((button) => button.text() === "Save")!.trigger("click");
    await vi.waitFor(() => expect(patches).toEqual([{ video_kbps: 8000 }]));
    wrapper.unmount();
  });

  it("keeps a value set some other way among the choices", async () => {
    saved = { ...DEFAULT_RULES, video_kbps: 3000 };
    const wrapper = await render();
    expect(choices(wrapper).map((choice) => choice.text())).toEqual(["1", "2", "3", "4", "8", "16", "32"]);
    expect(chosen(wrapper)).toBe("3");
    expect(fits(wrapper)).toBe("Enough for the camera in focus and 6 small videos at once");
    wrapper.unmount();
  });
});
