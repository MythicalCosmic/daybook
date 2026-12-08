/**
 * Pure helpers of the unchangeable lists (O‘zgarmas ro‘yxatlar), tested in __tests__/lists.test.ts.
 * A cell (topic × student) holds its latest "studied" line that no correction took back; its
 * history is every line of it, oldest first, corrections included.
 */
import type { StatusTone } from "@/components/StatusPill.vue";

import type { StudyListDetail, StudyListRow, StudyListState, StudyMark, StudyStudent, StudyTopic } from "./types";

export const LIST_STATE_TONES: Record<StudyListState, StatusTone> = { open: "info", sealed: "primary" };

export const cellKey = (topicId: number, studentId: number): string => `${topicId}:${studentId}`;

export interface StudyCell {
  topicId: number;
  studentId: number;
  /** The line the cell holds; null when it is empty. */
  standing: StudyMark | null;
  /** Every line of the cell, oldest first (corrections included). */
  history: StudyMark[];
  /** A line of the cell was taken back by a correction. */
  corrected: boolean;
}

const byNumber = (a: StudyMark, b: StudyMark) => a.number - b.number;

/** Every cell that has lines, by `cellKey`: its standing line and its history. */
export function cellsOf(marks: readonly StudyMark[]): Map<string, StudyCell> {
  const ordered = [...marks].sort(byNumber);
  const byId = new Map(ordered.map((mark) => [mark.id, mark]));
  // Taken back: by the line's own pointer or by a correction that names it.
  const takenBack = new Set<number>();
  for (const mark of ordered) {
    if (mark.kind === "studied" && mark.corrected_by_id !== null) takenBack.add(mark.id);
    if (mark.kind === "correction" && mark.corrects_id !== null) takenBack.add(mark.corrects_id);
  }
  const cells = new Map<string, StudyCell>();
  for (const mark of ordered) {
    // A correction sits in the cell of the line it takes back.
    const home = mark.kind === "correction" && mark.corrects_id !== null ? (byId.get(mark.corrects_id) ?? mark) : mark;
    const key = cellKey(home.topic_id, home.student_id);
    let cell = cells.get(key);
    if (!cell) {
      cell = { topicId: home.topic_id, studentId: home.student_id, standing: null, history: [], corrected: false };
      cells.set(key, cell);
    }
    cell.history.push(mark);
    if (mark.kind === "correction" || takenBack.has(mark.id)) cell.corrected = true;
    // Oldest first: the latest standing line wins.
    if (mark.kind === "studied" && !takenBack.has(mark.id)) cell.standing = mark;
  }
  return cells;
}

/** The line a cell holds, or null when it is empty. */
export function standingLine(marks: readonly StudyMark[], topicId: number, studentId: number): StudyMark | null {
  return cellsOf(marks).get(cellKey(topicId, studentId))?.standing ?? null;
}

/** Every line of a cell, oldest first. */
export function cellHistory(marks: readonly StudyMark[], topicId: number, studentId: number): StudyMark[] {
  return cellsOf(marks).get(cellKey(topicId, studentId))?.history ?? [];
}

export interface StudyProgress {
  /** Cells holding a line. */
  studied: number;
  /** Topics × students. */
  cells: number;
  /** Whole percent, 100 only when every cell holds a line. */
  percent: number;
  /** Students who studied each topic, by topic id. */
  byTopic: Record<number, number>;
  /** Topics each student studied, by student id. */
  byStudent: Record<number, number>;
}

export function percentOf(studied: number, cells: number): number {
  if (cells <= 0) return 0;
  return studied >= cells ? 100 : Math.floor((studied / cells) * 100);
}

/** How much of the list is studied: overall, per topic and per student. */
export function progressOf(list: Pick<StudyListDetail, "topics" | "students" | "marks">): StudyProgress {
  const cells = cellsOf(list.marks);
  const byTopic: Record<number, number> = {};
  const byStudent: Record<number, number> = {};
  for (const topic of list.topics) byTopic[topic.id] = 0;
  for (const student of list.students) byStudent[student.id] = 0;
  let studied = 0;
  for (const cell of cells.values()) {
    if (!cell.standing || !(cell.topicId in byTopic) || !(cell.studentId in byStudent)) continue;
    studied += 1;
    byTopic[cell.topicId]! += 1;
    byStudent[cell.studentId]! += 1;
  }
  const total = list.topics.length * list.students.length;
  return { studied, cells: total, percent: percentOf(studied, total), byTopic, byStudent };
}

export interface JournalLine {
  mark: StudyMark;
  topic: StudyTopic | null;
  student: StudyStudent | null;
  /** A "studied" line that was taken back: the correction that did it. */
  correctedBy: StudyMark | null;
  /** A correction: the line it takes back. */
  corrects: StudyMark | null;
}

/** Every line in order, as the bound journal reads, with what each one points at. */
export function journalOf(list: Pick<StudyListDetail, "topics" | "students" | "marks">): JournalLine[] {
  const ordered = [...list.marks].sort(byNumber);
  const byId = new Map(ordered.map((mark) => [mark.id, mark]));
  const correctionOf = new Map<number, StudyMark>();
  for (const mark of ordered) if (mark.kind === "correction" && mark.corrects_id !== null) correctionOf.set(mark.corrects_id, mark);
  const topics = new Map(list.topics.map((topic) => [topic.id, topic]));
  const students = new Map(list.students.map((student) => [student.id, student]));
  return ordered.map((mark) => {
    const corrects = mark.kind === "correction" && mark.corrects_id !== null ? (byId.get(mark.corrects_id) ?? null) : null;
    const home = corrects ?? mark;
    const correctedBy = mark.kind === "studied" ? ((mark.corrected_by_id !== null ? byId.get(mark.corrected_by_id) : undefined) ?? correctionOf.get(mark.id) ?? null) : null;
    return { mark, topic: topics.get(home.topic_id) ?? null, student: students.get(home.student_id) ?? null, correctedBy, corrects };
  });
}

/** Rows per state, for the filter's counts. */
export function stateCounts(rows: readonly Pick<StudyListRow, "state">[]): Record<StudyListState | "all", number> {
  const counts = { open: 0, sealed: 0, all: rows.length };
  for (const row of rows) counts[row.state] += 1;
  return counts;
}

/**
 * One topic per line, as typed or pasted: trimmed, inner spaces folded, empty lines dropped, and a
 * list's own numbering or bullets ("1.", "2)", "-", "•") taken off, since the list numbers topics.
 */
export function parseTitles(text: string): string[] {
  return text
    .split(/\r?\n/)
    .map((line) =>
      line
        .replace(/\s+/g, " ")
        .trim()
        .replace(/^(?:\d{1,3}[.)]|[-–—•*])\s+/, "")
        .trim(),
    )
    .filter(Boolean);
}

/** The small "by" under a mark: "Dilnoza Karimova" reads "Dilnoza K.". */
export function shortName(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length < 2) return parts[0] ?? "";
  return `${parts[0]} ${parts[1]!.charAt(0)}.`;
}

/** "2026-11-21" as "21.11". */
export function dayMonth(day: string | null | undefined): string {
  if (!day) return "";
  const [, month, date] = day.split("-");
  return month && date ? `${date}.${month}` : day;
}

/** "2026-11-21" as "21.11.2026". */
export function dottedDay(day: string | null | undefined): string {
  if (!day) return "";
  const [year, month, date] = day.split("-");
  return year && month && date ? `${date}.${month}.${year}` : day;
}

/** The start of a digest, as the screen shows it (the print shows it whole). */
export function shortDigest(digest: string | null | undefined, length: number): string {
  return (digest ?? "").slice(0, length);
}

/** A student's second line: the note written with the name, else the staff member's position. */
export function studentLine(student: Pick<StudyStudent, "note" | "position">): string {
  return student.note || student.position || "";
}

// Grades ------------------------------------------------------------------------------------

/** The whole grades a teacher taps; a half step (4.5) is the "+½" next to them. */
export const GRADES = [1, 2, 3, 4, 5] as const;
export const LOW_GRADE = 1;
export const TOP_GRADE = 5;

/** A grade as the server takes it: 1 to 5 in half steps. */
export function isGrade(value: unknown): value is number {
  return typeof value === "number" && value >= LOW_GRADE && value <= TOP_GRADE && Number.isInteger(value * 2);
}

export type GradeTone = "excellent" | "good" | "fair" | "poor";

/** How a grade (or an average) reads: 5 excellent, 4 good, 3 fair, below that poor. */
export function gradeTone(grade: number): GradeTone {
  if (grade >= 4.75) return "excellent";
  if (grade >= 3.75) return "good";
  if (grade >= 2.75) return "fair";
  return "poor";
}

/** The badge colours of each tone. */
export const GRADE_TONE_CLASSES: Record<GradeTone, string> = {
  excellent: "bg-success text-white",
  good: "bg-success-soft text-success",
  fair: "bg-warning-soft text-warning",
  poor: "bg-danger-soft text-danger",
};

/** The bar colours of each tone (the results' spread and averages). */
export const GRADE_BAR_CLASSES: Record<GradeTone, string> = {
  excellent: "bg-success",
  good: "bg-[color-mix(in_srgb,var(--c-success)_60%,transparent)]",
  fair: "bg-warning",
  poor: "bg-danger",
};

/** "4,5" / "5" (a grade) in the reader's language. */
export function formatGrade(grade: number | null | undefined, locale = "uz"): string {
  if (grade === null || grade === undefined) return "";
  return new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(grade);
}

/** "4,8" / "5,0" (an average): always one decimal, so a column of them lines up. */
export function formatAverage(average: number | null | undefined, locale = "uz"): string {
  if (average === null || average === undefined) return "";
  // The nudge keeps 4.45 (a float sum that lands on 4.4499…) rounding the way the server's exact sum does.
  return new Intl.NumberFormat(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(Math.round(average * 10 + 1e-9) / 10);
}

export function averageOf(grades: readonly number[]): number | null {
  if (!grades.length) return null;
  return grades.reduce((sum, grade) => sum + grade, 0) / grades.length;
}

export interface GradeLine {
  /** Average of the graded lines; null with none. */
  average: number | null;
  /** Lines with a grade. */
  graded: number;
}

/** The spread's buckets: 5, 4–4.5, 3–3.5, 2–2.5 and 1–1.5, by the whole grade. */
export type GradeSpread = Record<1 | 2 | 3 | 4 | 5, number>;

export interface GradeSummary extends GradeLine {
  byStudent: Record<number, GradeLine>;
  byTopic: Record<number, GradeLine>;
  spread: GradeSpread;
}

/** The grades of a list's standing lines: overall, per student, per topic and how they spread. */
export function gradesOf(list: Pick<StudyListDetail, "topics" | "students" | "marks">): GradeSummary {
  const perStudent = new Map<number, number[]>(list.students.map((student) => [student.id, []]));
  const perTopic = new Map<number, number[]>(list.topics.map((topic) => [topic.id, []]));
  const all: number[] = [];
  const spread: GradeSpread = { 1: 0, 2: 0, 3: 0, 4: 0, 5: 0 };
  for (const cell of cellsOf(list.marks).values()) {
    const grade = cell.standing?.grade;
    if (grade === null || grade === undefined || !perStudent.has(cell.studentId) || !perTopic.has(cell.topicId)) continue;
    all.push(grade);
    perStudent.get(cell.studentId)!.push(grade);
    perTopic.get(cell.topicId)!.push(grade);
    spread[Math.min(TOP_GRADE, Math.max(LOW_GRADE, Math.floor(grade))) as keyof GradeSpread] += 1;
  }
  const line = (grades: number[]): GradeLine => ({ average: averageOf(grades), graded: grades.length });
  return {
    ...line(all),
    byStudent: Object.fromEntries([...perStudent].map(([id, grades]) => [id, line(grades)])),
    byTopic: Object.fromEntries([...perTopic].map(([id, grades]) => [id, line(grades)])),
    spread,
  };
}

export interface RankedStudent {
  student: StudyStudent;
  /** 1, 2, 3…; students with the same average and topics share a place. Null without a grade. */
  place: number | null;
  average: number | null;
  graded: number;
  /** Topics with a standing line. */
  studied: number;
  /** Topics still without one. */
  missing: StudyTopic[];
}

/** Students by their average grade (then by how much they studied), ungraded ones last. */
export function rankingOf(list: Pick<StudyListDetail, "topics" | "students" | "marks">): RankedStudent[] {
  const cells = cellsOf(list.marks);
  const grades = gradesOf(list);
  const rows = list.students.map((student) => {
    const missing = list.topics.filter((topic) => !cells.get(cellKey(topic.id, student.id))?.standing);
    const line = grades.byStudent[student.id] ?? { average: null, graded: 0 };
    return { student, place: null as number | null, average: line.average, graded: line.graded, studied: list.topics.length - missing.length, missing };
  });
  rows.sort((a, b) => {
    if (a.average === null || b.average === null) {
      if (a.average !== b.average) return a.average === null ? 1 : -1;
    } else if (a.average !== b.average) return b.average - a.average;
    return b.studied - a.studied || a.student.number - b.student.number;
  });
  let place = 0;
  rows.forEach((row, index) => {
    if (row.average === null) return;
    const before = rows[index - 1];
    if (!before || before.average !== row.average || before.studied !== row.studied) place = index + 1;
    row.place = place;
  });
  return rows;
}

/**
 * The grid as rows of text for a spreadsheet: a header (number, topic, each student, the
 * average), one row per topic (a cell's grade, or its day when it has no grade), and the students'
 * averages at the bottom.
 */
export function gridRows(
  list: Pick<StudyListDetail, "topics" | "students" | "marks">,
  labels: { number: string; topic: string; average: string },
  locale = "uz",
): string[][] {
  const cells = cellsOf(list.marks);
  const grades = gradesOf(list);
  const header = [labels.number, labels.topic, ...list.students.map((student) => student.name), labels.average];
  const body = list.topics.map((topic) => [
    String(topic.number),
    topic.title,
    ...list.students.map((student) => {
      const line = cells.get(cellKey(topic.id, student.id))?.standing;
      if (!line) return "";
      return line.grade !== null ? formatGrade(line.grade, locale) : `✓ ${dayMonth(line.studied_on)}`;
    }),
    formatAverage(grades.byTopic[topic.id]?.average, locale),
  ]);
  const footer = ["", labels.average, ...list.students.map((student) => formatAverage(grades.byStudent[student.id]?.average, locale)), formatAverage(grades.average, locale)];
  return [header, ...body, footer];
}

/** A note worth showing under a line: not the grade an old line kept in its note. */
export function lineNote(mark: Pick<StudyMark, "note" | "grade_in_note">): string {
  return mark.grade_in_note ? "" : mark.note;
}
