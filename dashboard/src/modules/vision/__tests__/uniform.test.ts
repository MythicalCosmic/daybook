/**
 * Ko‘z › Settings › Staff uniform (docs/KOZ.md §4, §6.7): the main colour and an optional second
 * one, each a row of colour swatches. The second waits for a main colour and never offers it, goes
 * back to None when the main one goes Off, and saving sends both; the swatches are a radio group
 * the arrow keys move through, and every text exists in uz, ru and en.
 */
import type { VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import "@/core/modules";
import { mergeModuleMessages } from "@/i18n";
import { useSessionStore } from "@/stores/session";
import { company, json, me } from "@/test/fixtures";
import { mountWithProviders, testApp } from "@/test/plugins";

import en from "../i18n/en.json";
import ru from "../i18n/ru.json";
import uz from "../i18n/uz.json";
import { DEFAULT_RULES, UNIFORM_SWATCHES, changedSettings, pickMainUniform, secondUniformColors } from "../lib/rules";
import SettingsPage from "../pages/SettingsPage.vue";
import { UNIFORM_COLORS, type VisionSettings } from "../types";

describe("the uniform's colours", () => {
  it("are the contract's palette, each with a swatch", () => {
    expect(UNIFORM_COLORS).toEqual(["white", "beige", "light_blue", "blue", "green", "turquoise", "pink", "burgundy"]);
    expect(Object.keys(UNIFORM_SWATCHES).sort()).toEqual([...UNIFORM_COLORS].sort());
    for (const { hex } of Object.values(UNIFORM_SWATCHES)) expect(hex).toMatch(/^#[0-9a-f]{6}$/);
    expect([DEFAULT_RULES.staff_uniform, DEFAULT_RULES.staff_uniform_extra]).toEqual(["", ""]);
  });

  it("lose the second colour when the main one goes Off or becomes it", () => {
    const coat = { staff_uniform: "white", staff_uniform_extra: "beige" } as const;
    expect(pickMainUniform(coat, "")).toEqual({ staff_uniform: "", staff_uniform_extra: "" });
    expect(pickMainUniform(coat, "beige")).toEqual({ staff_uniform: "beige", staff_uniform_extra: "" });
    expect(pickMainUniform(coat, "green")).toEqual({ staff_uniform: "green", staff_uniform_extra: "beige" });
  });

  it("offer every colour but the main one as the second", () => {
    expect(secondUniformColors("")).toEqual([...UNIFORM_COLORS]);
    expect(secondUniformColors("white")).toEqual(["beige", "light_blue", "blue", "green", "turquoise", "pink", "burgundy"]);
  });

  it("are saved together when either one changes", () => {
    const saved: VisionSettings = { ...DEFAULT_RULES, staff_uniform: "white", staff_uniform_extra: "beige" };
    expect(changedSettings(saved, { ...saved, staff_uniform: "blue" })).toEqual({ staff_uniform: "blue", staff_uniform_extra: "beige" });
    expect(changedSettings(saved, { ...saved, staff_uniform_extra: "" })).toEqual({ staff_uniform: "white", staff_uniform_extra: "" });
    expect(changedSettings(saved, { ...saved, queue_people: 5 })).toEqual({ queue_people: 5 });
  });
});

describe("the staff uniform card", () => {
  let saved: VisionSettings;
  let patches: Array<Partial<VisionSettings>>;
  let refusal: Record<string, string[]> | null;

  beforeEach(() => {
    mergeModuleMessages("vision", { en });
    saved = { ...DEFAULT_RULES };
    patches = [];
    refusal = null;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string, init?: RequestInit) => {
        if (!String(input).includes("/vision/settings/")) return json({ detail: "Not found." }, 404);
        if (init?.method === "PATCH") {
          const body = JSON.parse(String(init.body)) as Partial<VisionSettings>;
          patches.push(body);
          if (refusal) return json(refusal, 400);
          saved = { ...saved, ...body };
        }
        return json(saved);
      }),
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  async function render(options: { canManage?: boolean } = {}) {
    const app = await testApp("/c/1/vision/settings");
    if (options.canManage === false) useSessionStore().me = me([company({ is_owner: false, permissions: ["vision.view"] })]);
    const { wrapper } = mountWithProviders(SettingsPage, { plugins: app.plugins });
    await vi.waitFor(() => expect(wrapper.find("[data-uniform-card]").exists()).toBe(true), { timeout: 4000 });
    return wrapper;
  }

  type Row = "main" | "extra";
  const group = (wrapper: VueWrapper, row: Row) => wrapper.find(`[data-uniform="${row}"] [role="radiogroup"]`);
  const swatches = (wrapper: VueWrapper, row: Row) => group(wrapper, row).findAll('[role="radio"]');
  const swatch = (wrapper: VueWrapper, row: Row, color: string) => group(wrapper, row).find(`[role="radio"][data-color="${color}"]`);
  const chosen = (wrapper: VueWrapper, row: Row) => group(wrapper, row).find('[role="radio"][aria-checked="true"]').attributes("data-color");
  const colours = (wrapper: VueWrapper, row: Row) => swatches(wrapper, row).map((radio) => radio.attributes("data-color"));
  const allDisabled = (wrapper: VueWrapper, row: Row) => swatches(wrapper, row).every((radio) => radio.attributes("disabled") !== undefined);
  const anyDisabled = (wrapper: VueWrapper, row: Row) => swatches(wrapper, row).some((radio) => radio.attributes("disabled") !== undefined);

  async function save(wrapper: VueWrapper): Promise<void> {
    const button = wrapper.findAll("button").find((candidate) => candidate.text() === "Save");
    expect(button, "the Save button").toBeDefined();
    await button!.trigger("click");
  }

  it("shows the main colour with Off first, named swatches, and a second one that waits for it", async () => {
    const wrapper = await render();
    const card = wrapper.find("[data-uniform-card]");
    expect(card.find("h2").text()).toBe("Staff uniform");
    expect(card.find("[data-uniform-note]").text()).toBe(en["vision.settings.uniform.hint"]);

    expect(swatches(wrapper, "main").map((radio) => radio.attributes("aria-label"))).toEqual(["Off", "White", "Beige", "Light blue", "Blue", "Green", "Turquoise", "Pink", "Burgundy"]);
    expect(chosen(wrapper, "main")).toBe("");
    expect(wrapper.find('[data-uniform="main"] [data-chosen]').text()).toBe("Off");
    expect(group(wrapper, "main").attributes("aria-labelledby")).toBe("koz-set-staff_uniform");
    expect(wrapper.find("#koz-set-staff_uniform").text()).toBe("Main colour");
    expect(anyDisabled(wrapper, "main")).toBe(false);

    // The second colour: None first, every swatch disabled, and a line that says why.
    expect(swatches(wrapper, "extra")[0]!.attributes("aria-label")).toBe("None");
    expect(chosen(wrapper, "extra")).toBe("");
    expect(allDisabled(wrapper, "extra")).toBe(true);
    expect(wrapper.find("[data-needs-main]").text()).toBe("Pick the main colour first.");
    expect(group(wrapper, "extra").attributes("aria-describedby")).toContain("koz-uniform-needs-main");
    wrapper.unmount();
  });

  it("enables the second colour once a main one is chosen, and never offers the main one", async () => {
    const wrapper = await render();
    await swatch(wrapper, "main", "white").trigger("click");

    expect(chosen(wrapper, "main")).toBe("white");
    expect(wrapper.find('[data-uniform="main"] [data-chosen]').text()).toBe("White");
    expect(anyDisabled(wrapper, "extra")).toBe(false);
    expect(colours(wrapper, "extra")).toEqual(["", "beige", "light_blue", "blue", "green", "turquoise", "pink", "burgundy"]);
    expect(wrapper.find("[data-needs-main]").exists()).toBe(false);

    await swatch(wrapper, "main", "burgundy").trigger("click");
    expect(colours(wrapper, "extra")).not.toContain("burgundy");
    expect(colours(wrapper, "extra")).toContain("white");
    wrapper.unmount();
  });

  it("clears the second colour when the main one goes back to Off, or becomes the second one", async () => {
    const wrapper = await render();
    await swatch(wrapper, "main", "white").trigger("click");
    await swatch(wrapper, "extra", "beige").trigger("click");
    expect(chosen(wrapper, "extra")).toBe("beige");

    await swatch(wrapper, "main", "beige").trigger("click");
    expect(chosen(wrapper, "extra")).toBe("");
    expect(swatch(wrapper, "extra", "beige").exists()).toBe(false);

    await swatch(wrapper, "extra", "white").trigger("click");
    expect(chosen(wrapper, "extra")).toBe("white");
    await swatch(wrapper, "main", "").trigger("click");
    expect(chosen(wrapper, "main")).toBe("");
    expect(chosen(wrapper, "extra")).toBe("");
    expect(allDisabled(wrapper, "extra")).toBe(true);
    // Back where it started: nothing to save.
    expect(wrapper.findAll("button").some((button) => button.text() === "Save")).toBe(false);
    wrapper.unmount();
  });

  it("saves both colours, also when only the main one changed", async () => {
    const wrapper = await render();
    await swatch(wrapper, "main", "white").trigger("click");
    await save(wrapper);
    await vi.waitFor(() => expect(patches).toEqual([{ staff_uniform: "white", staff_uniform_extra: "" }]));

    // The page reads the saved settings back, then the second colour goes with the main one.
    await vi.waitFor(() => expect(wrapper.findAll("button").some((button) => button.text() === "Save")).toBe(false));
    await swatch(wrapper, "extra", "beige").trigger("click");
    await save(wrapper);
    await vi.waitFor(() => expect(patches[1]).toEqual({ staff_uniform: "white", staff_uniform_extra: "beige" }));
    wrapper.unmount();
  });

  it("is one tab stop that lands on the chosen swatch, and the arrow keys move the choice round", async () => {
    const wrapper = await render();
    expect(group(wrapper, "main").attributes("tabindex")).toBe("0");
    // A row that waits for the main colour is out of the tab order.
    expect(group(wrapper, "extra").attributes("tabindex")).toBe("-1");

    (group(wrapper, "main").element as HTMLElement).focus();
    const off = swatch(wrapper, "main", "");
    expect(document.activeElement).toBe(off.element);

    await off.trigger("keydown", { key: "ArrowRight" });
    await vi.waitFor(() => expect(chosen(wrapper, "main")).toBe("white"));
    expect(document.activeElement).toBe(swatch(wrapper, "main", "white").element);

    await swatch(wrapper, "main", "white").trigger("keydown", { key: "ArrowLeft" });
    await swatch(wrapper, "main", "").trigger("keydown", { key: "ArrowLeft" });
    await vi.waitFor(() => expect(chosen(wrapper, "main")).toBe("burgundy"));
    expect(document.activeElement).toBe(swatch(wrapper, "main", "burgundy").element);
    wrapper.unmount();
  });

  it("shows the server's reason under the second colour", async () => {
    refusal = { staff_uniform_extra: ["Pick a second colour other than the main one."] };
    const wrapper = await render();
    await swatch(wrapper, "main", "white").trigger("click");
    await save(wrapper);
    await vi.waitFor(() => expect(wrapper.find('[data-setting="staff_uniform_extra"]').text()).toContain("Pick a second colour other than the main one."));
    wrapper.unmount();
  });

  it("reads the same without vision.manage, but nothing can be chosen", async () => {
    const wrapper = await render({ canManage: false });
    expect(allDisabled(wrapper, "main")).toBe(true);
    expect(allDisabled(wrapper, "extra")).toBe(true);
    expect(wrapper.find("[data-needs-main]").exists()).toBe(false);
    wrapper.unmount();
  });
});

describe("the uniform's texts", () => {
  const dictionaries: Record<string, Record<string, string>> = { uz, ru, en };

  it("name the card as the product does in uz, ru and en", () => {
    expect([uz["vision.settings.uniform.title"], ru["vision.settings.uniform.title"], en["vision.settings.uniform.title"]]).toEqual(["Xodimlar formasi", "Форма сотрудников", "Staff uniform"]);
  });

  it("name every colour and say everything else in all three languages", () => {
    const keys = [
      ...UNIFORM_COLORS.map((color) => `vision.uniform.${color}`),
      ...["staff_uniform", "staff_uniform_extra"].flatMap((key) => [`vision.settings.${key}`, `vision.settings.${key}.hint`]),
      ...["hint", "none", "needsMain"].map((key) => `vision.settings.uniform.${key}`),
    ];
    const missing = Object.entries(dictionaries).flatMap(([language, dictionary]) => keys.filter((key) => !dictionary[key]?.trim()).map((key) => `${language}: ${key}`));
    expect(missing).toEqual([]);
    // Each language names the eight colours apart.
    for (const dictionary of Object.values(dictionaries)) expect(new Set(UNIFORM_COLORS.map((color) => dictionary[`vision.uniform.${color}`])).size).toBe(8);
  });
});
