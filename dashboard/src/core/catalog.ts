/**
 * The console's information architecture: which module sits in which sidebar group, in what order,
 * behind which permission and switch, and what its pages are called (plan §6.1 and §13).
 *
 * Module engineers copy their entry into `defineModule` (id, group, order, perm, feature, hotkey,
 * routes and nav paths). registry.test.ts fails when a real module's group or order drifts from
 * here, so the sidebar stays in the order the plan designed. Paths are relative to /c/:companyId.
 * The dev mock (src/dev/stubModules.ts) builds placeholder modules from this table so the whole
 * shell can be seen before the packages land.
 *
 * Packages (§11, §13.7): W0 lead, A identity and setup, B tasks, C people and announcements,
 * D/I finance, E/J sales and stock, F attendance, G HR and hiring, H payroll, K AI, L leave,
 * N overview, insights, audit, exports, R recognition, T projects, Q knowledge and calendar,
 * Q1 learning (courses, lessons), Q2 quizzes and the tutor (docs/PLAN-LEARNING.md),
 * S people lifecycle, U CRM.
 */
import type { CompanyFeature } from "@/core/features";
import type { ModuleGroup } from "@/core/modules";
import type { PermRequirement } from "@/core/perms";

export interface CatalogPage {
  id: string;
  to: string;
  perm?: PermRequirement;
  feature?: CompanyFeature;
  /** Pulse counter shown as the item's badge. */
  badge?: string;
}

export interface CatalogEntry {
  id: string;
  group: ModuleGroup;
  order: number;
  /** Work package that owns the module. */
  pkg: string;
  perm?: PermRequirement;
  feature?: CompanyFeature;
  hotkey?: string;
  /** Pulse counter shown on the module's sidebar row. */
  badge?: string;
  pages: CatalogPage[];
}

export const CATALOG: readonly CatalogEntry[] = [
  // Overview. Egasi paneli first (v11): the owner's morning page, and their landing page.
  { id: "cockpit", group: "overview", order: 5, pkg: "P (v11)", perm: ["finance.view", "reports.view"], hotkey: "e", pages: [{ id: "owner", to: "owner" }] },
  { id: "overview", group: "overview", order: 10, pkg: "W0 → N", hotkey: "o", pages: [{ id: "today", to: "" }] },
  // Jonli (0.9): the whole chain live on one screen, and any day replayed. Whoever may open Attendance › Today.
  { id: "live", group: "overview", order: 12, pkg: "Live (0.9)", perm: "attendance.view", feature: "attendance", hotkey: "n", pages: [{ id: "board", to: "live" }] },
  { id: "inbox", group: "overview", order: 20, pkg: "W0", hotkey: "i", badge: "console.queue", pages: [{ id: "inbox", to: "inbox" }] },

  // Work
  {
    id: "tasks",
    group: "work",
    order: 10,
    pkg: "B",
    perm: ["tasks.view_all", "tasks.confirm", "tasks.assign"],
    hotkey: "t",
    badge: "tasks.review",
    pages: [
      { id: "all", to: "tasks", perm: "tasks.view_all" },
      { id: "reviews", to: "tasks/reviews", perm: ["tasks.confirm", "tasks.view_all", "tasks.assign"], badge: "tasks.review" },
      { id: "photos", to: "tasks/photos", perm: "tasks.view_all" },
    ],
  },
  // AI right after Tasks (v0.2): its agents do task work. Not behind the "ai" switch, since turning
  // AI on is what adds it (the Agents page offers that to owners).
  {
    id: "ai",
    group: "work",
    order: 15,
    pkg: "K",
    perm: "dashboard.access",
    pages: [
      { id: "agents", to: "ai" },
      // v11 U: Maslahatchi, the business advisor (its weekly review and chat).
      { id: "advisor", to: "ai/advisor", perm: "reports.view" },
      { id: "activity", to: "ai/activity" },
      { id: "voice", to: "ai/voice" },
      { id: "ask", to: "ai/ask", perm: "ai.use" },
    ],
  },
  {
    id: "projects",
    group: "work",
    order: 20,
    pkg: "T",
    hotkey: "j",
    pages: [
      { id: "all", to: "projects" },
      { id: "roadmap", to: "projects/roadmap" },
    ],
  },
  // Routines are not tasks (plan §15.2): Today, History, To confirm and the routines themselves.
  {
    id: "routines",
    group: "work",
    order: 30,
    pkg: "B",
    perm: ["tasks.templates", "tasks.view_all", "tasks.confirm"],
    hotkey: "r",
    badge: "tasks.routine_review",
    pages: [
      { id: "today", to: "routines", perm: "tasks.view_all" },
      { id: "history", to: "routines/history", perm: "tasks.view_all" },
      { id: "confirm", to: "routines/confirm", perm: "tasks.confirm", badge: "tasks.routine_review" },
      { id: "all", to: "routines/all", perm: "tasks.templates" },
    ],
  },
  { id: "reminders", group: "work", order: 40, pkg: "B", perm: "reminders.configure", pages: [{ id: "policies", to: "reminders" }] },

  // People
  {
    id: "people",
    group: "people",
    order: 10,
    pkg: "C",
    perm: "members.view",
    hotkey: "p",
    pages: [
      { id: "team", to: "people" },
      { id: "requests", to: "people/requests", perm: "members.approve", badge: "members.pending" },
      { id: "roles", to: "people/roles", perm: "roles.manage" },
      { id: "positions", to: "people/positions", perm: "positions.manage" },
    ],
  },
  {
    id: "attendance",
    group: "people",
    order: 20,
    pkg: "F",
    perm: "attendance.view",
    feature: "attendance",
    hotkey: "a",
    badge: "attendance.not_in",
    pages: [
      { id: "today", to: "attendance" },
      { id: "timesheet", to: "attendance/timesheet" },
      { id: "reports", to: "attendance/reports" },
      { id: "roster", to: "attendance/roster" },
      { id: "schedules", to: "attendance/schedules", perm: "attendance.manage" },
      { id: "swaps", to: "attendance/swaps", perm: "attendance.manage", badge: "attendance.swaps" },
      { id: "corrections", to: "attendance/corrections", perm: "attendance.manage", badge: "attendance.corrections" },
    ],
  },
  {
    // Face ID terminals (v8 F): its own module switch; attendance's permissions.
    id: "faceid",
    group: "people",
    order: 21,
    pkg: "F",
    perm: "attendance.view",
    feature: "face_id",
    badge: "faceid.unlinked",
    pages: [
      { id: "live", to: "faceid" },
      { id: "people", to: "faceid/people" },
      { id: "terminals", to: "faceid/terminals", perm: "attendance.manage" },
      { id: "settings", to: "faceid/settings", perm: "attendance.manage" },
    ],
  },
  {
    id: "timeoff",
    group: "people",
    order: 30,
    pkg: "C + L",
    perm: ["time_off.approve", "time_off.manage"],
    badge: "timeoff.pending",
    pages: [
      { id: "calendar", to: "time-off" },
      { id: "holidays", to: "time-off/holidays" },
      { id: "balances", to: "time-off/balances", perm: "time_off.manage" },
      { id: "types", to: "time-off/types", perm: "time_off.manage" },
    ],
  },
  {
    id: "hr",
    group: "people",
    order: 40,
    pkg: "G",
    perm: ["hr.view", "hr.hiring", "attendance.view"],
    feature: "hr",
    hotkey: "h",
    badge: "hr.expiring",
    pages: [
      { id: "overview", to: "hr", perm: "hr.view" },
      { id: "documents", to: "hr/documents", perm: "hr.view" },
      { id: "coverage", to: "hr/coverage", perm: ["hr.view", "attendance.view"] },
      { id: "contracts", to: "hr/contracts", perm: "hr.view" },
      { id: "templates", to: "hr/contract-templates", perm: "hr.manage" },
      { id: "policies", to: "hr/policies", perm: "hr.view" },
      { id: "celebrations", to: "hr/celebrations", perm: "hr.view" },
      { id: "hiring", to: "hr/hiring", perm: "hr.hiring" },
    ],
  },
  {
    id: "lifecycle",
    group: "people",
    order: 50,
    pkg: "S",
    perm: ["hr.view", "hr.discipline", "hr.suspend", "hr.terminate", "assets.manage", "reviews.manage"],
    feature: "hr",
    pages: [
      { id: "discipline", to: "lifecycle/discipline", perm: ["hr.discipline", "hr.view"] },
      { id: "suspensions", to: "lifecycle/suspensions", perm: ["hr.suspend", "hr.view"] },
      { id: "org", to: "lifecycle/org", perm: "hr.view" },
      { id: "terminations", to: "lifecycle/terminations", perm: ["hr.terminate", "hr.view"], badge: "lifecycle.resignations" },
      { id: "changes", to: "lifecycle/job-changes", perm: ["hr.manage", "hr.view"], badge: "lifecycle.job_changes" },
      { id: "equipment", to: "lifecycle/equipment", perm: ["assets.manage", "hr.manage"] },
      { id: "reviews", to: "lifecycle/reviews", perm: "reviews.manage" },
    ],
  },
  {
    id: "learning",
    group: "people",
    order: 55,
    pkg: "Q1",
    perm: ["learning.view", "learning.manage"],
    feature: "learning",
    hotkey: "l",
    pages: [
      { id: "overview", to: "learning" },
      { id: "courses", to: "learning/courses" },
      { id: "lessons", to: "learning/lessons" },
      { id: "people", to: "learning/people" },
      // v13: unchangeable lists (O‘zgarmas ro‘yxatlar), study registers kept like a bound journal.
      { id: "lists", to: "learning/lists" },
    ],
  },
  {
    id: "quizzes",
    group: "people",
    order: 56,
    pkg: "Q2",
    perm: ["learning.view", "learning.manage"],
    feature: "learning",
    hotkey: "q",
    pages: [
      { id: "quizzes", to: "learning/quizzes" },
      { id: "questions", to: "learning/questions", perm: "learning.manage" },
      { id: "checks", to: "learning/checks" },
      { id: "skills", to: "learning/skills" },
      { id: "tutor", to: "learning/tutor" },
    ],
  },
  {
    id: "recognition",
    group: "people",
    order: 60,
    pkg: "R",
    feature: "recognition",
    pages: [
      { id: "leaderboard", to: "recognition" },
      { id: "kudos", to: "recognition/kudos" },
      { id: "badges", to: "recognition/badges" },
    ],
  },

  // Money
  {
    id: "sales",
    group: "money",
    order: 10,
    pkg: "E + J",
    perm: ["sales.view", "sales.invoices"],
    feature: "sales",
    hotkey: "s",
    pages: [
      { id: "overview", to: "sales", perm: "sales.view" },
      { id: "shifts", to: "sales/shifts", perm: "sales.view", badge: "sales.to_verify" },
      { id: "cash", to: "sales/cash", perm: "sales.view" },
      { id: "cashiers", to: "sales/cashiers", perm: "sales.view" },
      { id: "entries", to: "sales/entries", perm: "sales.view" },
      { id: "lines", to: "sales/lines", perm: "sales.view" },
      { id: "import", to: "sales/import", perm: "sales.manage", badge: "sales.unmatched" },
      { id: "targets", to: "sales/targets", perm: "sales.view" },
      { id: "invoices", to: "sales/invoices", perm: ["sales.view", "sales.invoices"], badge: "sales.invoices_overdue" },
      { id: "customers", to: "sales/customers", perm: "sales.view" },
      { id: "setup", to: "sales/setup", perm: "sales.view" },
    ],
  },
  // Stock first in Money (plan §14.6.4): a pharmacy lives on its medicines.
  {
    id: "stock",
    group: "money",
    order: 5,
    pkg: "J1",
    perm: ["sales.view", "stock.manage", "stock.operate"],
    feature: "stock",
    badge: "inventory.to_post",
    pages: [
      { id: "products", to: "stock/products" },
      { id: "levels", to: "stock/levels", badge: "inventory.low" },
      { id: "expiry", to: "stock/expiry", badge: "inventory.expiring" },
      { id: "receipts", to: "stock/receipts", badge: "inventory.to_post" },
      { id: "transfers", to: "stock/transfers" },
      { id: "writeoffs", to: "stock/write-offs" },
      { id: "counts", to: "stock/counts" },
      { id: "recalls", to: "stock/recalls" },
      { id: "defektura", to: "stock/defektura" },
      { id: "suppliers", to: "stock/suppliers" },
      { id: "journals", to: "stock/journals", perm: "stock.controlled" },
    ],
  },
  {
    id: "finance",
    group: "money",
    order: 30,
    pkg: "D + I",
    perm: ["finance.view", "finance.record", "finance.approve"],
    feature: "finance",
    hotkey: "f",
    pages: [
      { id: "overview", to: "finance", perm: "finance.view" },
      { id: "accounts", to: "finance/accounts", perm: "finance.view" },
      { id: "transactions", to: "finance/transactions" },
      { id: "debts", to: "finance/debts", perm: "finance.view", badge: "finance.overdue" },
      { id: "counterparties", to: "finance/counterparties", perm: "finance.view" },
      { id: "reports", to: "finance/reports", perm: "finance.view" },
      { id: "settings", to: "finance/settings", perm: "finance.manage" },
      { id: "budgets", to: "finance/budgets", perm: "finance.view" },
      { id: "recurring", to: "finance/recurring", perm: "finance.view" },
      { id: "calendar", to: "finance/calendar", perm: "finance.view" },
      { id: "claims", to: "finance/claims", perm: "finance.approve", badge: "finance.claims" },
      // v11 K: the owner's money (a sidebar row of its own).
      { id: "myMoney", to: "finance/my-money", perm: "finance.manage" },
      // v12 L: loans and the tax calendar.
      { id: "loans", to: "finance/loans", perm: "finance.view" },
      { id: "taxes", to: "finance/taxes", perm: "finance.view" },
    ],
  },
  {
    // v12 C: the business's own contracts (leases, suppliers, services), not HR's employment ones.
    id: "contracts",
    group: "money",
    order: 37,
    pkg: "C (v12)",
    perm: "finance.view",
    pages: [{ id: "list", to: "contracts", perm: "finance.view" }],
  },
  {
    id: "assets",
    group: "money",
    order: 35,
    pkg: "v6",
    perm: ["assets.manage", "finance.view"],
    feature: "assets",
    pages: [
      { id: "items", to: "assets/items" },
      { id: "depreciation", to: "assets/depreciation" },
      { id: "planning", to: "assets/planning" },
      { id: "permits", to: "assets/permits" },
      { id: "counts", to: "assets/counts" },
    ],
  },
  {
    id: "payroll",
    group: "money",
    order: 40,
    pkg: "H",
    perm: ["payroll.view", "payroll.propose", "payroll.manage"],
    feature: "payroll",
    hotkey: "y",
    pages: [
      { id: "runs", to: "payroll", perm: "payroll.view" },
      { id: "pay", to: "payroll/pay", perm: "payroll.view" },
      { id: "adjustments", to: "payroll/adjustments", badge: "payroll.pending" },
      { id: "rules", to: "payroll/rules", perm: "payroll.manage" },
      { id: "advances", to: "payroll/advances", perm: ["payroll.manage", "payroll.pay"] },
    ],
  },
  // v11 K: business goals measured from the company's own data.
  { id: "goals", group: "money", order: 45, pkg: "K11", perm: "reports.view", pages: [{ id: "list", to: "goals" }] },
  { id: "crm", group: "money", order: 50, pkg: "U", perm: ["crm.view", "crm.manage"], pages: [{ id: "deals", to: "crm" }] },

  // Communication
  {
    id: "comms",
    group: "comms",
    order: 10,
    pkg: "C",
    perm: "announcements.send",
    hotkey: "m",
    pages: [{ id: "announcements", to: "announcements" }],
  },
  { id: "groups", group: "comms", order: 20, pkg: "A", perm: "groups.manage", pages: [{ id: "groups", to: "groups" }] },
  { id: "agenda", group: "comms", order: 30, pkg: "Q", hotkey: "c", pages: [{ id: "calendar", to: "calendar" }] },
  { id: "knowledge", group: "comms", order: 40, pkg: "Q", hotkey: "k", pages: [{ id: "spaces", to: "knowledge" }] },

  // Insights. Ko‘z first (docs/KOZ.md): the cameras as a sensor, visitors, queues and alerts.
  {
    id: "vision",
    group: "insights",
    order: 5,
    pkg: "Ko‘z C",
    perm: "vision.view",
    feature: "vision",
    hotkey: "v",
    pages: [
      { id: "overview", to: "vision" },
      { id: "live", to: "vision/live" },
      { id: "alerts", to: "vision/alerts" },
      { id: "review", to: "vision/review", perm: "vision.video" },
      { id: "cameras", to: "vision/cameras", perm: "vision.manage" },
      { id: "settings", to: "vision/settings" },
    ],
  },
  {
    id: "reports",
    group: "insights",
    order: 10,
    pkg: "B",
    perm: "reports.view",
    pages: [
      { id: "team", to: "reports/team" },
      { id: "routines", to: "reports/routines" },
    ],
  },
  {
    id: "insights",
    group: "insights",
    order: 20,
    pkg: "N",
    perm: "reports.view",
    badge: "insights.open",
    pages: [
      { id: "insights", to: "insights" },
      { id: "briefings", to: "briefings" },
    ],
  },

  // Company
  { id: "settings", group: "company", order: 10, pkg: "A", hotkey: ",", pages: [{ id: "panels", to: "settings" }] },
  { id: "exports", group: "company", order: 20, pkg: "W0 → N", perm: "data.export", pages: [{ id: "list", to: "exports" }] },
  { id: "audit", group: "company", order: 30, pkg: "N", perm: "audit.view", pages: [{ id: "log", to: "audit" }] },
];

/**
 * Modules with no sidebar row: `auth` brings only public routes (A); `setup` is "Get started",
 * reached from the progress pill in the `shell.nav.top` slot (A).
 */
export const CATALOG_HEADLESS: readonly string[] = ["auth", "setup"];

export function catalogEntry(id: string): CatalogEntry | undefined {
  return CATALOG.find((entry) => entry.id === id);
}
