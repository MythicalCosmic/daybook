/**
 * The replay engine of "Jonli" (Live): pure TypeScript, no Vue. `prepare` sorts one day's payload
 * once; `snapshot(prepared, t)` then answers "what was true at moment t" (who is in which branch,
 * who is late or still expected, tasks done/open/overdue, the latest fridge reading, sales so far)
 * and `feed(prepared, t)` lists what happened up to t, newest first. Every lookup is a binary
 * search over arrays sorted once, so the playhead can be dragged at 60 fps.
 *
 * Times are epoch milliseconds. Wall-clock times (opening hours, the clock labels) use the
 * company's UTC offset carried by the payload's own timestamps (Uzbekistan has no daylight saving).
 */
import type { Currency } from "@/api/types";

import type { AbsentRow, ExpectedShift, LiveBranch, LivePayload, LivePerson, LiveTask, Reading, ReadingPoint, SalesBucket, Stay } from "./types";

export const MINUTE = 60_000;
/** Width of one bar of the timeline's heat strip. */
export const DENSITY_MINUTES = 10;
/** Width of one sales bucket (the endpoint's). */
export const SALES_MINUTES = 15;
/** Shifts starting within this many minutes get an empty seat; later ones are a "next shift" line. */
export const SEAT_HORIZON_MINUTES = 120;

// ─── Time ───────────────────────────────────────────────────────────────────

/** Minutes east of UTC from an ISO timestamp's suffix ("+05:00" → 300, "Z" → 0). */
export function offsetOf(iso: string): number {
  const match = /([+-])(\d{2}):?(\d{2})$/.exec(iso);
  if (!match) return 0;
  const minutes = Number(match[2]) * 60 + Number(match[3]);
  return match[1] === "-" ? -minutes : minutes;
}

export function parseIso(iso: string): number {
  return Date.parse(iso);
}

/** Minutes since local midnight (0–1439) of an instant, at a UTC offset. */
export function wallMinutes(ms: number, offset: number): number {
  const minutes = Math.floor(ms / MINUTE) + offset;
  return ((minutes % 1440) + 1440) % 1440;
}

const pad = (n: number) => (n < 10 ? `0${n}` : String(n));

/** "08:41", or "08:41:07" with seconds, at a UTC offset. */
export function clockAt(ms: number, offset: number, seconds = false): string {
  const local = new Date(ms + offset * MINUTE);
  const text = `${pad(local.getUTCHours())}:${pad(local.getUTCMinutes())}`;
  return seconds ? `${text}:${pad(local.getUTCSeconds())}` : text;
}

/** "08:00" → 480; null for anything else. */
export function hhmm(text: string | null | undefined): number | null {
  if (!text) return null;
  const match = /^(\d{1,2}):(\d{2})/.exec(text);
  return match ? Number(match[1]) * 60 + Number(match[2]) : null;
}

/** Index of the first value greater than `x` in an ascending array (= how many are ≤ x). */
export function upperBound(values: ArrayLike<number>, x: number): number {
  let lo = 0;
  let hi = values.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (values[mid]! <= x) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

// ─── Prepared day ───────────────────────────────────────────────────────────

export type EventKind = "arrived" | "late" | "left" | "task_done" | "task_overdue" | "reading" | "first_sale";

export interface LiveEvent {
  /** Stable across refetches: the row's id and the kind. */
  key: string;
  kind: EventKind;
  at: number;
  branch: number | null;
  person: number | null;
  /** Late arrival, overdue task, reading out of range. */
  bad: boolean;
  stay?: Stay;
  task?: LiveTask;
  reading?: Reading;
  point?: ReadingPoint;
  sale?: SalesBucket;
}

interface TimedStay {
  row: Stay;
  in: number;
  /** Infinity while still there. */
  out: number;
}

interface TimedShift {
  row: ExpectedShift;
  start: number;
  end: number;
}

interface TimedTask {
  row: LiveTask;
  due: number | null;
  done: number | null;
}

interface PointSeries {
  point: ReadingPoint;
  times: number[];
  rows: Reading[];
}

interface BranchSales {
  times: number[];
  /** Running totals: amounts[i] = sum of buckets 0..i. */
  amounts: number[];
  counts: number[];
  /** One value per 15-minute slot of the axis (0 where nothing was sold). */
  slots: number[];
}

export interface DensityBucket {
  start: number;
  count: number;
  bad: number;
}

export interface Prepared {
  payload: LivePayload;
  /** Company UTC offset, minutes. */
  offset: number;
  /** The drawn part of the day: the window, stretched to now if today runs past it. */
  start: number;
  end: number;
  /** Server clock at the response. */
  now: number;
  /** Where replay stops: now (today) or the window's end (another day). */
  last: number;
  isToday: boolean;
  branches: LiveBranch[];
  people: Map<number, LivePerson>;
  /** Whether anyone in the payload counts as a pharmacist (false when HR is off: no coverage pills). */
  hasPharmacists: boolean;
  attendance: boolean;
  tasks: boolean;
  readings: boolean;
  sales: boolean;
  currency: Currency;
  stays: TimedStay[];
  stayIns: number[];
  shifts: TimedShift[];
  /** Each person's first shift of the day (where an absent person's seat goes). */
  firstShift: Map<number, TimedShift>;
  absent: Map<number, AbsentRow>;
  taskRows: TimedTask[];
  points: PointSeries[];
  salesByBranch: Map<number | null, BranchSales>;
  /** First slot's start; slot i covers [salesStart + i·15 min, …). */
  salesStart: number;
  events: LiveEvent[];
  eventTimes: number[];
  density: DensityBucket[];
}

export interface PrepareOptions {
  /** Keep one branch only. */
  branch?: number | null;
}

const KIND_ORDER: Record<EventKind, number> = { first_sale: 0, arrived: 1, late: 1, reading: 2, task_overdue: 3, task_done: 4, left: 5 };

function byTime<T extends { at: number }>(a: T, b: T): number {
  return a.at - b.at;
}

export function prepare(payload: LivePayload, options: PrepareOptions = {}): Prepared {
  const only = options.branch ?? null;
  const keep = (branch: number | null | undefined) => only === null || branch === only;
  const offset = offsetOf(payload.window.start || payload.now);
  const now = parseIso(payload.now);
  const windowStart = parseIso(payload.window.start);
  const windowEnd = parseIso(payload.window.end);
  const end = payload.is_today ? Math.max(windowEnd, Math.ceil(now / (60 * MINUTE)) * 60 * MINUTE) : windowEnd;
  const start = Math.min(windowStart, end);
  const last = payload.is_today ? Math.min(Math.max(now, start), end) : end;

  const branches = payload.branches.filter((b) => keep(b.id));
  const people = new Map(payload.people.map((p) => [p.id, p]));

  const attendance = payload.attendance;
  const stays: TimedStay[] = (attendance?.stays ?? [])
    .filter((s) => keep(s.branch))
    .map((row) => ({ row, in: parseIso(row.in), out: row.out ? parseIso(row.out) : Infinity }))
    .sort((a, b) => a.in - b.in || a.row.id - b.row.id);
  const shifts: TimedShift[] = (attendance?.expected ?? [])
    .filter((s) => keep(s.branch))
    .map((row) => ({ row, start: parseIso(row.start), end: parseIso(row.end) }))
    .sort((a, b) => a.start - b.start || a.row.person - b.row.person);
  const firstShift = new Map<number, TimedShift>();
  for (const shift of shifts) if (!firstShift.has(shift.row.person)) firstShift.set(shift.row.person, shift);
  const absent = new Map<number, AbsentRow>();
  for (const row of attendance?.absent ?? []) if (only === null || row.branch === only || row.branch === null) absent.set(row.person, row);

  const taskRows: TimedTask[] = (payload.tasks?.items ?? [])
    .filter((task) => only === null || task.branch === only)
    .map((row) => ({ row, due: row.due ? parseIso(row.due) : null, done: row.done ? parseIso(row.done) : null }));

  const pointRows = (payload.readings?.points ?? []).filter((point) => keep(point.branch));
  const points: PointSeries[] = pointRows.map((point) => {
    const rows = (payload.readings?.items ?? []).filter((r) => r.point === point.id).sort((a, b) => parseIso(a.at) - parseIso(b.at));
    return { point, rows, times: rows.map((r) => parseIso(r.at)) };
  });

  const salesStart = start;
  const slotCount = Math.max(1, Math.ceil((end - salesStart) / (SALES_MINUTES * MINUTE)));
  const salesByBranch = new Map<number | null, BranchSales>();
  const buckets = (payload.sales?.buckets ?? []).filter((b) => keep(b.branch)).map((row) => ({ row, at: parseIso(row.at) }));
  buckets.sort(byTime);
  for (const { row, at } of buckets) {
    let entry = salesByBranch.get(row.branch);
    if (!entry) {
      entry = { times: [], amounts: [], counts: [], slots: new Array<number>(slotCount).fill(0) };
      salesByBranch.set(row.branch, entry);
    }
    const amount = Number(row.amount) || 0;
    entry.times.push(at);
    entry.amounts.push((entry.amounts.at(-1) ?? 0) + amount);
    entry.counts.push((entry.counts.at(-1) ?? 0) + row.count);
    const slot = Math.floor((at - salesStart) / (SALES_MINUTES * MINUTE));
    if (slot >= 0 && slot < slotCount) entry.slots[slot]! += amount;
  }

  // Everything that happened, once, in time order. Overdue moments that are still ahead of the
  // server's clock haven't happened yet; nothing after `now` is an event.
  const events: LiveEvent[] = [];
  for (const { row, in: arrivedAt, out } of stays) {
    events.push({
      key: `in:${row.id}`,
      kind: row.late_min > 0 ? "late" : "arrived",
      at: arrivedAt,
      branch: row.branch,
      person: row.person,
      bad: row.late_min > 0,
      stay: row,
    });
    if (out !== Infinity) events.push({ key: `out:${row.id}`, kind: "left", at: out, branch: row.branch, person: row.person, bad: false, stay: row });
  }
  for (const { row, due, done } of taskRows) {
    if (due !== null && (done === null || done > due)) {
      events.push({ key: `overdue:${row.id}`, kind: "task_overdue", at: due, branch: row.branch, person: row.person, bad: true, task: row });
    }
    if (done !== null) events.push({ key: `done:${row.id}`, kind: "task_done", at: done, branch: row.branch, person: row.person, bad: false, task: row });
  }
  for (const series of points) {
    series.rows.forEach((reading, i) => {
      events.push({
        key: `reading:${series.point.id}:${series.times[i]}`,
        kind: "reading",
        at: series.times[i]!,
        branch: series.point.branch,
        person: reading.person,
        bad: !reading.ok,
        reading,
        point: series.point,
      });
    });
  }
  const sold = new Set<number | null>();
  for (const { row, at } of buckets) {
    if (sold.has(row.branch) || row.count <= 0) continue;
    sold.add(row.branch);
    events.push({ key: `sale:${row.branch}`, kind: "first_sale", at, branch: row.branch, person: null, bad: false, sale: row });
  }
  const happened = events.filter((event) => event.at <= now);
  happened.sort((a, b) => a.at - b.at || KIND_ORDER[a.kind] - KIND_ORDER[b.kind] || a.key.localeCompare(b.key));

  const width = DENSITY_MINUTES * MINUTE;
  const density: DensityBucket[] = [];
  for (let at = start; at < end; at += width) density.push({ start: at, count: 0, bad: 0 });
  for (const event of happened) {
    const index = Math.floor((event.at - start) / width);
    const bucket = density[index];
    if (!bucket) continue;
    bucket.count += 1;
    if (event.bad) bucket.bad += 1;
  }

  return {
    payload,
    offset,
    start,
    end,
    now,
    last,
    isToday: payload.is_today,
    branches,
    people,
    hasPharmacists: payload.people.some((p) => p.pharmacist),
    attendance: attendance !== null,
    tasks: payload.tasks !== null,
    readings: payload.readings !== null && pointRows.length > 0,
    sales: payload.sales !== null,
    currency: (payload.sales?.currency ?? "UZS") as Currency,
    stays,
    stayIns: stays.map((s) => s.in),
    shifts,
    firstShift,
    absent,
    taskRows,
    points,
    salesByBranch,
    salesStart,
    events: happened,
    eventTimes: happened.map((e) => e.at),
    density,
  };
}

// ─── A moment ───────────────────────────────────────────────────────────────

export type SeatState = "present" | "missing" | "upcoming" | "absent" | "excused";

export interface Seat {
  person: LivePerson;
  state: SeatState;
  /** The stay that makes them present. */
  stay: Stay | null;
  /** When they came in (present) or their shift starts (missing, upcoming). */
  since: number;
  lateMin: number;
  shift: ExpectedShift | null;
}

export interface TaskCounts {
  done: number;
  open: number;
  overdue: number;
  total: number;
}

export interface PointState {
  point: ReadingPoint;
  reading: Reading | null;
  at: number | null;
  bad: boolean;
}

export interface SalesState {
  sum: number;
  count: number;
  /** Slot values up to t (later slots are cut). */
  series: number[];
}

export interface RoomState {
  branch: LiveBranch;
  /** Inside opening hours at t; null when the branch has no hours. */
  open: boolean | null;
  /** Present people, earliest arrival first. */
  present: Seat[];
  /** Expected and not in: late first ("missing"), then shifts starting within two hours ("upcoming"). */
  waiting: Seat[];
  /** Shifts further ahead: how many people and the first start. */
  later: { count: number; first: number } | null;
  /** Marked absent or excused for the day: faded seats, so "5/6" says who the sixth is. */
  absent: Seat[];
  left: number;
  late: number;
  expected: number;
  /** A pharmacy open at t: whether a pharmacist is in; null when it doesn't apply. */
  covered: boolean | null;
  tasks: TaskCounts;
  readings: PointState[];
  sales: SalesState | null;
}

export interface Totals {
  present: number;
  expected: number;
  late: number;
  missing: number;
  absent: number;
  tasks: TaskCounts;
  readingsBad: number;
  readingsTaken: number;
  readingsTotal: number;
  salesSum: number;
  salesCount: number;
  /** Pharmacies open at t with nobody qualified in. */
  uncovered: number;
}

export interface Snapshot {
  t: number;
  rooms: RoomState[];
  totals: Totals;
}

function emptyTasks(): TaskCounts {
  return { done: 0, open: 0, overdue: 0, total: 0 };
}

export function taskStateAt(task: { due: number | null; done: number | null }, t: number): "done" | "overdue" | "open" {
  if (task.done !== null && task.done <= t) return "done";
  if (task.due !== null && task.due <= t) return "overdue";
  return "open";
}

/** Whether a branch is inside its opening hours at t (null when it has none). */
export function openAt(branch: LiveBranch, t: number, offset: number): boolean | null {
  if (branch.open_24h) return branch.open_today;
  if (!branch.open_today) return false;
  const opens = hhmm(branch.opens_at);
  const closes = hhmm(branch.closes_at);
  if (opens === null || closes === null) return null;
  const now = wallMinutes(t, offset);
  if (opens === closes) return true;
  return opens < closes ? now >= opens && now < closes : now >= opens || now < closes;
}

function salesAt(entry: BranchSales | undefined, t: number, p: Prepared): SalesState {
  if (!entry) return { sum: 0, count: 0, series: [] };
  const index = upperBound(entry.times, t) - 1;
  const cut = Math.floor((t - p.salesStart) / (SALES_MINUTES * MINUTE)) + 1;
  return {
    sum: index >= 0 ? entry.amounts[index]! : 0,
    count: index >= 0 ? entry.counts[index]! : 0,
    series: entry.slots.slice(0, Math.max(0, Math.min(entry.slots.length, cut))),
  };
}

export function snapshot(p: Prepared, t: number): Snapshot {
  // Who is in, per branch: stays that began by t and haven't ended (out is exclusive).
  const reached = upperBound(p.stayIns, t);
  const presentBy = new Map<number | null, Map<number, TimedStay>>();
  const presentAnywhere = new Set<number>();
  const cameBy = new Map<number | null, Set<number>>();
  const lateBy = new Map<number | null, Set<number>>();
  for (let i = 0; i < reached; i++) {
    const stay = p.stays[i]!;
    const branch = stay.row.branch;
    let came = cameBy.get(branch);
    if (!came) cameBy.set(branch, (came = new Set()));
    came.add(stay.row.person);
    if (stay.row.late_min > 0) {
      let late = lateBy.get(branch);
      if (!late) lateBy.set(branch, (late = new Set()));
      late.add(stay.row.person);
    }
    if (stay.out <= t) continue;
    let here = presentBy.get(branch);
    if (!here) presentBy.set(branch, (here = new Map()));
    // Two open stays of one person (a forgotten check-out): the later one counts.
    here.set(stay.row.person, stay);
    presentAnywhere.add(stay.row.person);
  }

  const shiftsBy = new Map<number | null, TimedShift[]>();
  for (const shift of p.shifts) {
    const list = shiftsBy.get(shift.row.branch);
    if (list) list.push(shift);
    else shiftsBy.set(shift.row.branch, [shift]);
  }

  const tasksBy = new Map<number | null, TaskCounts>();
  const totalsTasks = emptyTasks();
  for (const task of p.taskRows) {
    const state = taskStateAt(task, t);
    let counts = tasksBy.get(task.row.branch);
    if (!counts) tasksBy.set(task.row.branch, (counts = emptyTasks()));
    counts[state] += 1;
    counts.total += 1;
    totalsTasks[state] += 1;
    totalsTasks.total += 1;
  }

  const pointStates: PointState[] = p.points.map((series) => {
    const index = upperBound(series.times, t) - 1;
    const reading = index >= 0 ? series.rows[index]! : null;
    return { point: series.point, reading, at: index >= 0 ? series.times[index]! : null, bad: !!reading && !reading.ok };
  });

  const expectedAll = new Set<number>(presentAnywhere);
  let missingAll = 0;
  let uncovered = 0;
  const rooms: RoomState[] = p.branches.map((branch) => {
    const here = presentBy.get(branch.id) ?? new Map<number, TimedStay>();
    const came = cameBy.get(branch.id) ?? new Set<number>();
    const present: Seat[] = [...here.values()]
      .sort((a, b) => a.in - b.in || a.row.person - b.row.person)
      .flatMap((stay) => {
        const person = p.people.get(stay.row.person);
        return person ? [{ person, state: "present" as const, stay: stay.row, since: stay.in, lateMin: stay.row.late_min, shift: null }] : [];
      });
    const expected = new Set<number>(here.keys());
    const waiting: Seat[] = [];
    const seen = new Set<number>();
    let later = null as { count: number; first: number } | null;
    for (const shift of shiftsBy.get(branch.id) ?? []) {
      const id = shift.row.person;
      expected.add(id);
      expectedAll.add(id);
      if (seen.has(id) || here.has(id) || presentAnywhere.has(id) || p.absent.has(id) || came.has(id)) continue;
      const person = p.people.get(id);
      if (!person) continue;
      if (shift.start <= t && t < shift.end) {
        seen.add(id);
        waiting.push({ person, state: "missing", stay: null, since: shift.start, lateMin: Math.floor((t - shift.start) / MINUTE), shift: shift.row });
      } else if (shift.start > t) {
        seen.add(id);
        if (shift.start - t <= SEAT_HORIZON_MINUTES * MINUTE) waiting.push({ person, state: "upcoming", stay: null, since: shift.start, lateMin: 0, shift: shift.row });
        else later = { count: (later?.count ?? 0) + 1, first: Math.min(later?.first ?? Infinity, shift.start) };
      }
    }
    waiting.sort((a, b) => (a.state === b.state ? a.since - b.since : a.state === "missing" ? -1 : 1));
    const absentSeats: Seat[] = [];
    for (const [id, row] of p.absent) {
      const shift = p.firstShift.get(id) ?? null;
      if ((shift ? shift.row.branch : row.branch) !== branch.id || here.has(id) || presentAnywhere.has(id)) continue;
      const person = p.people.get(id);
      if (!person) continue;
      expected.add(id);
      expectedAll.add(id);
      absentSeats.push({ person, state: row.status === "excused" ? "excused" : "absent", stay: null, since: shift?.start ?? 0, lateMin: 0, shift: shift?.row ?? null });
    }
    absentSeats.sort((a, b) => a.person.name.localeCompare(b.person.name));
    const missing = waiting.filter((seat) => seat.state === "missing").length;
    missingAll += missing;

    const open = openAt(branch, t, p.offset);
    const covered =
      p.attendance && p.hasPharmacists && branch.kind === "pharmacy" && open !== false && (open === true || here.size > 0)
        ? present.some((seat) => seat.person.pharmacist)
        : null;
    if (covered === false) uncovered += 1;

    let left = 0;
    for (const id of came) if (!here.has(id) && !presentAnywhere.has(id)) left += 1;

    return {
      branch,
      open,
      present,
      waiting,
      later,
      absent: absentSeats,
      left,
      late: lateBy.get(branch.id)?.size ?? 0,
      expected: expected.size,
      covered,
      tasks: tasksBy.get(branch.id) ?? emptyTasks(),
      readings: pointStates.filter((state) => state.point.branch === branch.id),
      sales: p.sales ? salesAt(p.salesByBranch.get(branch.id), t, p) : null,
    };
  });

  let salesSum = 0;
  let salesCount = 0;
  if (p.sales) {
    for (const entry of p.salesByBranch.values()) {
      const state = salesAt(entry, t, p);
      salesSum += state.sum;
      salesCount += state.count;
    }
  }
  const lateAll = new Set<number>();
  for (const set of lateBy.values()) for (const id of set) lateAll.add(id);

  return {
    t,
    rooms,
    totals: {
      present: presentAnywhere.size,
      expected: expectedAll.size,
      late: lateAll.size,
      missing: missingAll,
      absent: p.absent.size,
      tasks: totalsTasks,
      readingsBad: pointStates.filter((s) => s.bad).length,
      readingsTaken: pointStates.filter((s) => s.reading).length,
      readingsTotal: pointStates.length,
      salesSum,
      salesCount,
      uncovered,
    },
  };
}

// ─── Feed and timeline ──────────────────────────────────────────────────────

export interface FeedOptions {
  branch?: number | null;
  limit?: number;
}

/** What happened up to t (inclusive), newest first. */
export function feed(p: Prepared, t: number, options: FeedOptions = {}): LiveEvent[] {
  const limit = options.limit ?? 40;
  const only = options.branch ?? null;
  const out: LiveEvent[] = [];
  for (let i = upperBound(p.eventTimes, t) - 1; i >= 0 && out.length < limit; i--) {
    const event = p.events[i]!;
    if (only === null || event.branch === only) out.push(event);
  }
  return out;
}

/** How many events happened up to t (for "show more"). */
export function eventCount(p: Prepared, t: number, branch: number | null = null): number {
  const reached = upperBound(p.eventTimes, t);
  if (branch === null) return reached;
  let count = 0;
  for (let i = 0; i < reached; i++) if (p.events[i]!.branch === branch) count += 1;
  return count;
}

/** Tasks one person finished by t. */
export function tasksDoneBy(p: Prepared, person: number, t: number): number {
  let count = 0;
  for (const task of p.taskRows) if (task.row.person === person && task.done !== null && task.done <= t) count += 1;
  return count;
}

/** Timeline marks: arrivals and overdue moments. */
export function markers(p: Prepared): Array<{ at: number; kind: "arrival" | "late" | "overdue" | "reading" }> {
  const out: Array<{ at: number; kind: "arrival" | "late" | "overdue" | "reading" }> = [];
  for (const event of p.events) {
    if (event.kind === "arrived") out.push({ at: event.at, kind: "arrival" });
    else if (event.kind === "late") out.push({ at: event.at, kind: "late" });
    else if (event.kind === "task_overdue") out.push({ at: event.at, kind: "overdue" });
    else if (event.kind === "reading" && event.bad) out.push({ at: event.at, kind: "reading" });
  }
  return out;
}

/** How many people were in at each step of the axis (10 minutes), for the "at work" curve. */
export function presenceCurve(p: Prepared, stepMinutes = DENSITY_MINUTES): Array<{ at: number; present: number }> {
  const out: Array<{ at: number; present: number }> = [];
  for (let at = p.start; at <= p.end; at += stepMinutes * MINUTE) {
    const reached = upperBound(p.stayIns, at);
    const people = new Set<number>();
    for (let i = 0; i < reached; i++) if (p.stays[i]!.out > at) people.add(p.stays[i]!.row.person);
    out.push({ at, present: people.size });
  }
  return out;
}

/** Keeps t inside the replayable part of the day. */
export function clampTime(p: Prepared, t: number): number {
  return Math.min(p.last, Math.max(p.start, t));
}

/** Hour ticks inside the axis (each a whole local hour). */
export function hourTicks(p: Prepared): number[] {
  const hour = 60 * MINUTE;
  const local = p.start + p.offset * MINUTE;
  const first = Math.ceil(local / hour) * hour - p.offset * MINUTE;
  const ticks: number[] = [];
  for (let at = first; at <= p.end; at += hour) ticks.push(at);
  return ticks;
}

/** A stable colour (1–8) for a person: initials keep their tint across refreshes and pages. */
export function toneOf(id: number): number {
  return (Math.imul(id, 2654435761) >>> 0) % 8;
}
