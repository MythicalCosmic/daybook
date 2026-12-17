/**
 * The contract's defaults (docs/KOZ.md §6.7) and their limits: the settings page shows each
 * default beside its value, and the live view uses them until the company's settings arrive. Also
 * the staff uniform's swatches and the rule that keeps its two colours a valid pair.
 */
import { UNIFORM_COLORS, type CameraRole, type UniformColor, type VisionSettings } from "../types";

export const DEFAULT_RULES: VisionSettings = {
  queue_people: 3,
  queue_wait_s: 120,
  unattended_s: 90,
  clear_after_s: 15,
  cooldown_s: 120,
  analysis_fps: 2,
  live_fps: 2,
  privacy_blur: false,
  alert_photo: true,
  record_counter: true,
  record_hours: 24,
  staff_uniform: "",
  staff_uniform_extra: "",
  notify_on_shift: true,
  notify_managers: true,
  stats_keep_days: 400,
  photos_keep_days: 30,
  clips_keep_days: 30,
  video_kbps: 4000,
};

export type NumericSetting = {
  [K in keyof VisionSettings]: VisionSettings[K] extends number ? K : never;
}[keyof VisionSettings];

export type BooleanSetting = {
  [K in keyof VisionSettings]: VisionSettings[K] extends boolean ? K : never;
}[keyof VisionSettings];

/**
 * How each uniform colour is drawn on the settings page: soft fabric tones, not the brand's chart
 * colours. `tick` is the colour of the check mark that reads on it; white also gets a hairline.
 */
export const UNIFORM_SWATCHES: Record<UniformColor, { hex: string; tick: "dark" | "light" }> = {
  white: { hex: "#ffffff", tick: "dark" },
  beige: { hex: "#d8c3a0", tick: "dark" },
  light_blue: { hex: "#a9c9e8", tick: "dark" },
  blue: { hex: "#2f5ea8", tick: "light" },
  green: { hex: "#3f8f6a", tick: "light" },
  turquoise: { hex: "#3aaea9", tick: "dark" },
  pink: { hex: "#eeb2c6", tick: "dark" },
  burgundy: { hex: "#7a2235", tick: "light" },
};

type Uniform = Pick<VisionSettings, "staff_uniform" | "staff_uniform_extra">;

/**
 * The uniform after a new main colour: Off takes the second colour with it, and so does making
 * the second colour the main one (the two always differ).
 */
export function pickMainUniform(current: Uniform, main: UniformColor | ""): Uniform {
  const extra = main && current.staff_uniform_extra !== main ? current.staff_uniform_extra : "";
  return { staff_uniform: main, staff_uniform_extra: extra };
}

/** The colours the second one can be: any but the main one. */
export function secondUniformColors(main: UniformColor | ""): UniformColor[] {
  return UNIFORM_COLORS.filter((color) => color !== main);
}

export const LIMITS: Record<NumericSetting, [min: number, max: number]> = {
  queue_people: [1, 20],
  queue_wait_s: [15, 1800],
  unattended_s: [15, 1800],
  clear_after_s: [5, 120],
  cooldown_s: [0, 3600],
  analysis_fps: [1, 5],
  live_fps: [1, 4],
  record_hours: [1, 168],
  stats_keep_days: [30, 800],
  photos_keep_days: [1, 365],
  clips_keep_days: [1, 365],
  video_kbps: [500, 50_000],
};

/** The live video's upload per box the settings page offers, kbit/s: 1, 2, 4, 8, 16 and 32 Mbit/s. */
export const VIDEO_KBPS_CHOICES: readonly number[] = [1000, 2000, 4000, 8000, 16000, 32000];

/** What a video costs of that upload, kbit/s (docs/KOZ.md §13.2). */
export const VIDEO_COST = { hd: 1000, sd: 300 } as const;

/** The order cameras are listed in: the counter first, as it matters most. */
export const ROLE_ORDER: readonly CameraRole[] = ["counter", "entrance", "floor", "storeroom", "other"];

/** A number inside its limits (a typed 0 or 9999 is pulled back, never sent). */
export function clampSetting(key: NumericSetting, value: number): number {
  const [min, max] = LIMITS[key];
  if (!Number.isFinite(value)) return DEFAULT_RULES[key];
  return Math.min(max, Math.max(min, Math.round(value)));
}

/**
 * The settings that differ from the saved ones, ready for PATCH. The uniform's two colours go
 * together when either changed: the server checks them as a pair.
 */
export function changedSettings(saved: VisionSettings, draft: VisionSettings): Partial<VisionSettings> {
  const out: Partial<VisionSettings> = {};
  for (const key of Object.keys(draft) as Array<keyof VisionSettings>) {
    if (draft[key] !== saved[key]) (out as Record<string, unknown>)[key] = draft[key];
  }
  if ("staff_uniform" in out || "staff_uniform_extra" in out) {
    out.staff_uniform = draft.staff_uniform;
    out.staff_uniform_extra = draft.staff_uniform_extra;
  }
  return out;
}
