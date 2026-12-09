/**
 * Jonli (Live): the whole pharmacy chain on one screen, live, and any day replayed like a film
 * ("Kun filmi"). Staff appear in their branches as they check in (Face ID, the bot), tasks tick to
 * done, fridge readings and the day's sales come in; the timeline replays the day from one
 * `GET live/` payload (engine.ts). Whoever may open Attendance › Today may open it.
 */
import { RadioTower } from "@lucide/vue";

import { defineModule } from "@/core/modules";

import { routes } from "./routes";

export default defineModule({
  id: "live",
  group: "overview",
  order: 12,
  icon: RadioTower,
  title: "live.title",
  perm: "attendance.view",
  feature: "attendance",
  hotkey: "n",
  live: true,
  routes,
  // Check-ins, tasks, storage readings and sales: any of them moving refetches the day.
  invalidates: ["attendance", "tasks", "sales", "storage", "faceid", "companies.branches"],
  commands: (ctx) => [
    {
      id: "live.board",
      title: ctx.t("live.cmd.open"),
      icon: RadioTower,
      keywords: ["live", "jonli", "онлайн", "now", "hozir", "сейчас", "film", "replay"],
      run: () => ctx.go("live"),
    },
    {
      id: "live.tv",
      title: ctx.t("live.cmd.tv"),
      icon: RadioTower,
      keywords: ["tv", "screen", "ekran", "экран", "wall"],
      run: () => ctx.go("live?tv=1"),
    },
  ],
  deepLinks: { live: () => "live" },
  messages: (language) => import(`./i18n/${language}.json`),
});
