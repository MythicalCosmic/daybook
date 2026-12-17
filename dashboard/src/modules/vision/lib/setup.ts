/**
 * What a pharmacy's cameras still lack before Ko‘z counts on them (docs/KOZ.md §4), so a new owner
 * sets one up in minutes: each camera's next step (its role, its switch, its zones), and the page's
 * four steps (roles, switches, zones, the staff uniform) with what each one would do now.
 */
import type { Camera, CameraRole, VisionSettings, ZoneKind } from "../types";
import { missingZones } from "./look";
import { suggestRole, suggestedRoles } from "./roles";

/** Roles Ko‘z counts on: the others (storeroom, not set) show pictures only. */
const COUNTING: readonly CameraRole[] = ["counter", "entrance", "floor"];

export type CameraNext =
  /** No role yet; `suggested` when its name says one. */
  | { kind: "role"; suggested: CameraRole | null }
  /** A counting role, but its switch is off. */
  | { kind: "enable" }
  /** Its role needs zones it doesn't have. */
  | { kind: "zones"; zones: ZoneKind[] };

/** The one thing to do next on this camera, or null when it is set up. */
export function cameraNext(camera: Camera): CameraNext | null {
  if (camera.role === "other") {
    const suggested = suggestRole(camera.name);
    return { kind: "role", suggested: suggested === "other" ? null : suggested };
  }
  const zones = missingZones(camera.role, camera.zones.map((zone) => zone.kind));
  if (zones.length) return { kind: "zones", zones };
  if (!camera.enabled && COUNTING.includes(camera.role)) return { kind: "enable" };
  return null;
}

/** The words of a zone step: both counter zones together, else each one. */
export function zonesNextKey(zones: readonly ZoneKind[]): string {
  if (zones.includes("queue") && zones.includes("staff")) return "vision.cameras.next.zones.counter";
  return `vision.cameras.next.zones.${zones[0] ?? "queue"}`;
}

export interface SetupStep {
  id: "roles" | "enable" | "zones" | "uniform";
  done: boolean;
  /** How many cameras it is about. */
  count: number;
  optional?: boolean;
}

export interface Setup {
  steps: SetupStep[];
  done: number;
  /** Cameras whose role their name suggests (what "Roles from names" would set). */
  suggestions: Array<{ camera: Camera; role: CameraRole }>;
  /** Counting cameras that are off (what "Turn them on" would switch). */
  off: Camera[];
  /** Counting cameras still without the zones they need. */
  zones: Camera[];
  /** Every step but the optional ones is done. */
  complete: boolean;
}

export function setupOf(cameras: readonly Camera[], settings: Pick<VisionSettings, "staff_uniform"> | null): Setup {
  const suggestions = suggestedRoles(cameras);
  const unset = cameras.filter((camera) => camera.role === "other").length;
  const counting = cameras.some((camera) => camera.role === "counter" || camera.role === "entrance");
  const off = cameras.filter((camera) => !camera.enabled && COUNTING.includes(camera.role));
  const zones = cameras.filter((camera) => missingZones(camera.role, camera.zones.map((zone) => zone.kind)).length > 0);
  const steps: SetupStep[] = [
    // Done when the names have nothing more to say and something counts; a camera that stays
    // "Not set" on purpose (an office) doesn't hold it up.
    { id: "roles", done: !suggestions.length && counting, count: suggestions.length || unset },
    { id: "enable", done: !off.length && cameras.some((camera) => camera.enabled), count: off.length },
    { id: "zones", done: !zones.length && counting, count: zones.length },
    { id: "uniform", done: !!settings?.staff_uniform, count: 0, optional: true },
  ];
  const done = steps.filter((step) => step.done).length;
  // The uniform is optional: the guide is done when the rest is.
  return { steps, done, suggestions, off, zones, complete: steps.every((step) => step.done || step.optional) };
}
