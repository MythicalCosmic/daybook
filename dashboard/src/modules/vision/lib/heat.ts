/**
 * The day's heat layer (docs/KOZ.md §12.3): where people stood, counted by the box on a small grid,
 * drawn as a soft gradient under the boxes. Counts are shown on a log scale: where people stand
 * all day (the pharmacist, the till) counts thousands of times more than a path walked once, and on
 * a straight or square-root scale everything but those few spots would vanish. Empty cells stay
 * clear so the picture shows through.
 */
import type { HeatGrid } from "../types";

type RGB = [number, number, number];

/** Teal (a few) → yellow → orange → red (most). */
const STOPS: Array<[number, RGB]> = [
  [0, [45, 212, 191]],
  [0.45, [250, 204, 21]],
  [0.75, [249, 115, 22]],
  [1, [239, 68, 68]],
];

/** How strong a cell reads, 0..1: its count against the day's busiest cell, on a log scale. */
export function heatLevel(count: number, max: number): number {
  if (!(count > 0) || !(max > 0)) return 0;
  return Math.min(1, Math.log1p(count) / Math.log1p(max));
}

/** RGBA for a cell at level `level` (`heatLevel`). */
export function heatRamp(level: number): [number, number, number, number] {
  if (!(level > 0)) return [0, 0, 0, 0];
  const x = Math.min(1, level);
  let i = 1;
  while (i < STOPS.length - 1 && STOPS[i]![0] < x) i++;
  const [x0, c0] = STOPS[i - 1]!;
  const [x1, c1] = STOPS[i]!;
  const f = x1 === x0 ? 0 : (x - x0) / (x1 - x0);
  const rgb = c0.map((c, k) => Math.round(c + (c1[k]! - c) * f)) as RGB;
  // Faint where few stood, never fully opaque: the picture shows through everywhere.
  const alpha = Math.round(255 * Math.min(0.9, 0.34 + 0.56 * x));
  return [rgb[0], rgb[1], rgb[2], alpha];
}

/** The grid as RGBA pixels, one per cell. */
export function heatPixels(grid: HeatGrid): Uint8ClampedArray {
  const { gw, gh, cells } = grid;
  const max = grid.max > 0 ? grid.max : Math.max(0, ...cells);
  const out = new Uint8ClampedArray(gw * gh * 4);
  if (!max) return out;
  for (let i = 0; i < gw * gh; i++) {
    const [r, g, b, a] = heatRamp(heatLevel(cells[i] ?? 0, max));
    out.set([r, g, b, a], i * 4);
  }
  return out;
}

/** A grid with the right shape (the box's answer, checked). */
export function isHeatGrid(raw: unknown): raw is HeatGrid {
  if (!raw || typeof raw !== "object") return false;
  const grid = raw as HeatGrid;
  return Number.isInteger(grid.gw) && Number.isInteger(grid.gh) && grid.gw > 0 && grid.gh > 0 && grid.gw * grid.gh <= 1 << 16 && Array.isArray(grid.cells) && grid.cells.length === grid.gw * grid.gh;
}

/** Draws the grid stretched over `w` × `h`, blurred into a soft field, over a light dark wash so
 * the colours stand out on a bright picture. */
export function drawHeat(ctx: CanvasRenderingContext2D, grid: HeatGrid, w: number, h: number): void {
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = "rgba(8, 10, 14, 0.22)";
  ctx.fillRect(0, 0, w, h);
  const cell = document.createElement("canvas");
  cell.width = grid.gw;
  cell.height = grid.gh;
  const cellCtx = cell.getContext("2d");
  if (!cellCtx) return;
  cellCtx.putImageData(new ImageData(heatPixels(grid) as Uint8ClampedArray<ArrayBuffer>, grid.gw, grid.gh), 0, 0);
  ctx.save();
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.filter = `blur(${Math.max(2, Math.round(Math.min(w / grid.gw, h / grid.gh) * 0.5))}px)`;
  ctx.drawImage(cell, 0, 0, w, h);
  ctx.restore();
}
