/**
 * A Ko‘z box's own account of itself (docs/KOZ.md §6.8, §14.4, §14.5), read for the boxes list:
 * since when it runs, why it last stopped, its gaps, and the PC it runs on, in plain words. The
 * box sends what it knows (`health` is null from a box older than 0.4, and any key may be missing),
 * so every reading here copes with a missing value.
 */
import { INTERRUPTION_WHYS, type Agent, type AgentHealth, type Interruption, type InterruptionWhy } from "../types";

/** How much a stop should worry the owner: the box broke, the PC went away, or someone did it. */
export type WhyTone = "bad" | "warn" | "calm";

export const WHY_TONE: Record<InterruptionWhy, WhyTone> = {
  crash: "bad",
  hang: "bad",
  unknown: "bad",
  restarted: "warn",
  shutdown: "warn",
  paused: "warn",
  offline: "warn",
  closed: "calm",
  stopped: "calm",
};

/** A stop's word as one the dashboard has a sentence for (a new word from a newer box: unknown). */
export function whyOf(why: string | null | undefined): InterruptionWhy {
  return (INTERRUPTION_WHYS as readonly string[]).includes(why ?? "") ? (why as InterruptionWhy) : "unknown";
}

const time = (iso: string | null | undefined): number | null => {
  const ms = iso ? Date.parse(iso) : NaN;
  return Number.isFinite(ms) ? ms : null;
};

/** When the box's supervisor started (ms), from its last report. */
export function upSince(health: AgentHealth | null | undefined): number | null {
  const at = time(health?.at);
  return at !== null && typeof health?.up_s === "number" ? at - health.up_s * 1000 : null;
}

/** How long it has run (s): from its last report, carried on to `now` while it is online. */
export function runningFor(agent: Agent, now: number): number | null {
  const health = agent.health;
  if (!health || typeof health.up_s !== "number") return null;
  const at = time(health.at);
  if (!agent.online || at === null) return health.up_s;
  return health.up_s + Math.max(0, now - at) / 1000;
}

/** Since when an offline box has been silent (ms): its open gap, else when it was last heard. */
export function silentSince(agent: Agent): number | null {
  if (agent.online) return null;
  const open = (agent.interruptions ?? []).find((gap) => gap.to === null);
  return time(open?.from) ?? time(agent.last_seen_at);
}

/** A gap's length (s): to its end, or to `now` while it lasts. */
export function gapLength(gap: Interruption, now: number): number | null {
  const from = time(gap.from);
  const to = gap.to === null ? now : time(gap.to);
  return from === null || to === null ? null : Math.max(0, (to - from) / 1000);
}

/** "11th Gen Intel(R) Core(TM) i5-1135G7 @ 2.40GHz" → "11th Gen Intel Core i5-1135G7". */
export function cpuName(raw: string | null | undefined): string | null {
  if (!raw?.trim()) return null;
  return raw
    .replace(/\((?:R|TM|C)\)/gi, "")
    .replace(/\bCPU\b/g, "")
    .replace(/@.*$/, "")
    .replace(/\s+/g, " ")
    .trim();
}

/** "Intel(R) Iris(R) Xe Graphics" → "Intel Iris Xe Graphics". */
export function adapterName(raw: string | null | undefined): string | null {
  if (!raw?.trim()) return null;
  return raw.replace(/\((?:R|TM|C)\)/gi, "").replace(/\s+/g, " ").trim();
}

/** "yolox_s" → "YOLOX-s", as the docs name the detectors. */
export function modelName(raw: string | null | undefined): string | null {
  if (!raw?.trim()) return null;
  const match = /^yolox[_-](\w+)$/i.exec(raw.trim());
  return match ? `YOLOX-${match[1]!.toLowerCase()}` : raw.trim();
}

/** Megabytes as gigabytes with one decimal (12000 → 11.7). */
export function gigabytes(mb: number | null | undefined): number | null {
  return typeof mb === "number" && Number.isFinite(mb) ? Math.round((mb / 1024) * 10) / 10 : null;
}
