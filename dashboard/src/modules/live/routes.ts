/**
 * The one route of Jonli (Live), a child of /c/:companyId: `live` (`?date=`, `?branch=`, `?tv=1`).
 * The page loads lazily through lazy.ts.
 */
import type { RouteRecordRaw } from "vue-router";

/** One import for every lazy piece (lazy.ts explains why). */
export const lazy = () => import("./lazy");

export const routes: RouteRecordRaw[] = [
  {
    path: "live",
    name: "live.board",
    component: () => lazy().then((m) => m.pages.board()),
    // "full": the page lays itself out to the window (rooms and feed scroll inside, the timeline docked).
    meta: { title: "live.title", perm: "attendance.view", feature: "attendance", layout: "full" },
  },
];
