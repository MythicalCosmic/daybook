/**
 * "Jonli" (Live): the shape of `GET live/` (the contract shared with the backend). One request
 * carries a company's whole day; the replay engine (engine.ts) answers "what was true at moment t"
 * from it, so any moment of the day can be shown without another request.
 *
 * Times are ISO 8601 with the company's UTC offset, money is a decimal string, ids are integers.
 * A section is `null` when its module is off or the viewer may not see it: the page simply doesn't
 * draw it.
 */

export type Iso = string;

export type BranchKind = "pharmacy" | "warehouse" | "office";

export interface LiveBranch {
  id: number;
  name: string;
  code: string;
  kind: BranchKind | string;
  /** "08:00", or null when the branch has no hours. */
  opens_at: string | null;
  closes_at: string | null;
  open_24h: boolean;
  /** Open on this date's weekday (always true for a 24 h branch). */
  open_today: boolean;
  address: string;
  lat: number | null;
  lng: number | null;
}

export interface LivePerson {
  /** Membership id. */
  id: number;
  name: string;
  short: string;
  initials: string;
  position: string | null;
  /** Counts for "a qualified pharmacist is on duty". */
  pharmacist: boolean;
  avatar: string | null;
}

export interface ExpectedShift {
  person: number;
  /** null only on company-wide rows, for viewers who see every branch. */
  branch: number | null;
  start: Iso;
  end: Iso;
}

export type StaySource = "app" | "bot" | "manual" | "system" | "face";
export type StayStatus = "open" | "closed" | "auto_closed";

export interface Stay {
  id: number;
  person: number;
  branch: number | null;
  /** Before the day's start for a night shift that ran past midnight. */
  in: Iso;
  /** null: still there. */
  out: Iso | null;
  /** null for a record made without a source. */
  source: StaySource | string | null;
  late_min: number;
  status: StayStatus | string;
}

export interface AbsentRow {
  person: number;
  branch: number | null;
  status: "absent" | "excused";
}

export interface LiveAttendance {
  expected: ExpectedShift[];
  stays: Stay[];
  absent: AbsentRow[];
}

export type ProofKind = "photo" | "text" | "file" | "reading";

export interface LiveTask {
  id: number;
  title: string;
  branch: number | null;
  person: number | null;
  due: Iso | null;
  /** When it was finished, else null. */
  done: Iso | null;
  status: string;
  /** Finished after its due time, or still open past it (as of the payload's `now`). */
  late: boolean;
  proof: ProofKind | null;
}

export interface ReadingPoint {
  id: number;
  name: string;
  branch: number | null;
  unit: string;
  min: number | null;
  max: number | null;
}

export interface Reading {
  point: number;
  at: Iso;
  value: number;
  ok: boolean;
  person: number | null;
}

export interface SalesBucket {
  branch: number | null;
  /** Start of a 15-minute bucket. */
  at: Iso;
  amount: string;
  count: number;
}

export interface LivePayload {
  date: string;
  is_today: boolean;
  now: Iso;
  timezone: string;
  window: { start: Iso; end: Iso };
  company: { id: number; name: string };
  branches: LiveBranch[];
  people: LivePerson[];
  attendance: LiveAttendance | null;
  tasks: { items: LiveTask[] } | null;
  readings: { points: ReadingPoint[]; items: Reading[] } | null;
  sales: { currency: string; buckets: SalesBucket[] } | null;
}
