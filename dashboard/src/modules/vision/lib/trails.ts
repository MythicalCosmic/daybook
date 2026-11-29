/**
 * Trails on the live picture: where each person's feet were over the last few seconds, drawn as
 * a line that fades with age. Points are the foot point of the box (docs/KOZ.md §4) in normalized
 * coordinates; a person's trail ends a few seconds after they leave the picture. Nothing is kept
 * beyond that and nothing leaves the page.
 */
import { footPoint, type Box } from "./tracks";

export interface TrailPoint {
  x: number;
  y: number;
  /** `performance.now()` or `Date.now()` time of the frame. */
  t: number;
}

export type Trails = Map<number, TrailPoint[]>;

export const TRAIL_MS = 4_000;
/** Closer than this to the last point (normalized) is the same place: no new point. */
const STILL = 0.004;

/** The trails after one more frame. A new Map; the old one is left as it was. */
export function addToTrails(trails: Trails, people: readonly { track: number; box: Box }[], t: number, keepMs = TRAIL_MS): Trails {
  const next: Trails = new Map();
  for (const [track, points] of trails) {
    const kept = points.filter((point) => t - point.t <= keepMs);
    if (kept.length) next.set(track, kept);
  }
  for (const person of people) {
    const [x, y] = footPoint(person.box);
    const points = next.get(person.track) ?? [];
    const last = points[points.length - 1];
    if (last && Math.hypot(last.x - x, last.y - y) < STILL) {
      points[points.length - 1] = { x: last.x, y: last.y, t };
    } else points.push({ x, y, t });
    next.set(person.track, points);
  }
  return next;
}

export interface TrailPart {
  /** [x, y] normalized, oldest first; consecutive parts share their joining point. */
  points: Array<[number, number]>;
  opacity: number;
  /** A factor of the line's width. */
  width: number;
}

const LOOK = [
  { opacity: 0.85, width: 1 },
  { opacity: 0.55, width: 0.85 },
  { opacity: 0.3, width: 0.7 },
  { opacity: 0.14, width: 0.55 },
];

/** One trail as parts of falling opacity, newest first: SVG can't fade one line along its length. */
export function trailParts(points: readonly TrailPoint[], now: number, keepMs = TRAIL_MS): TrailPart[] {
  if (points.length < 2) return [];
  const slot = keepMs / LOOK.length;
  const bucketOf = (point: TrailPoint) => Math.min(LOOK.length - 1, Math.max(0, Math.floor((now - point.t) / slot)));
  const groups: Array<{ bucket: number; points: Array<[number, number]> }> = [];
  let previous: TrailPoint | null = null;
  for (const point of points) {
    if (now - point.t > keepMs) {
      previous = point;
      continue;
    }
    const bucket = bucketOf(point);
    const current = groups[groups.length - 1];
    if (!current || current.bucket !== bucket) {
      const start: Array<[number, number]> = previous ? [[previous.x, previous.y]] : [];
      groups.push({ bucket, points: [...start, [point.x, point.y]] });
    } else current.points.push([point.x, point.y]);
    previous = point;
  }
  return groups
    .filter((group) => group.points.length >= 2)
    .map((group) => ({ points: group.points, ...LOOK[group.bucket]! }))
    .reverse();
}
