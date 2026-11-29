/**
 * The layers over the live picture and the wall's size: trails of where feet were (fading with
 * age), the day's heat on its grid, and the wall "on one screen" for up to 24 cameras and more.
 */
import { describe, expect, it } from "vitest";

import { heatLevel, heatPixels, heatRamp, isHeatGrid } from "../lib/heat";
import { TRAIL_MS, addToTrails, trailParts, type Trails } from "../lib/trails";
import { fitGrid } from "../lib/wallGrid";

const at = (track: number, x: number, y = 0.2): { track: number; box: [number, number, number, number] } => ({ track, box: [x, y, 0.1, 0.5] });

describe("trails", () => {
  it("follows each person's foot point and forgets the old part", () => {
    let trails: Trails = new Map();
    trails = addToTrails(trails, [at(1, 0.1), at(2, 0.5)], 0);
    trails = addToTrails(trails, [at(1, 0.2)], 1000);
    expect(trails.get(1)).toEqual([
      { x: 0.15000000000000002, y: 0.7, t: 0 },
      { x: 0.25, y: 0.7, t: 1000 },
    ]);
    trails = addToTrails(trails, [at(1, 0.3)], TRAIL_MS + 500);
    // The point at 0 ms is older than the trail; person 2 left long ago.
    expect(trails.get(1)!.map((p) => p.t)).toEqual([1000, TRAIL_MS + 500]);
    expect(trails.has(2)).toBe(false);
  });

  it("doesn't pile up points for someone standing still", () => {
    let trails: Trails = new Map();
    for (let t = 0; t < 2000; t += 125) trails = addToTrails(trails, [at(1, 0.4)], t);
    expect(trails.get(1)).toHaveLength(1);
    expect(trails.get(1)![0]!.t).toBe(1875);
  });

  it("leaves the trail it was given as it was", () => {
    const before: Trails = new Map([[1, [{ x: 0.1, y: 0.7, t: 0 }]]]);
    addToTrails(before, [at(1, 0.6)], 100);
    expect(before.get(1)).toHaveLength(1);
  });

  it("fades with age, the newest part strongest and joined to the next", () => {
    const points = [0, 500, 1000, 1500, 2000, 2500, 3000, 3500].map((t, i) => ({ x: i / 10, y: 0.5, t }));
    const parts = trailParts(points, 3600);
    expect(parts.length).toBeGreaterThanOrEqual(3);
    expect(parts[0]!.opacity).toBeGreaterThan(parts[parts.length - 1]!.opacity);
    for (let i = 0; i < parts.length - 1; i++) expect(parts[i]!.points[0]).toEqual(parts[i + 1]!.points[parts[i + 1]!.points.length - 1]);
    expect(trailParts([{ x: 0, y: 0, t: 0 }], 10)).toEqual([]);
  });
});

describe("the heat layer", () => {
  it("is clear where nobody stood and warmer and stronger where many did", () => {
    expect(heatRamp(0)).toEqual([0, 0, 0, 0]);
    const few = heatRamp(0.02);
    const most = heatRamp(1);
    expect(few[3]).toBeGreaterThan(0);
    expect(most[3]).toBeGreaterThan(few[3]);
    expect(most[3]).toBeLessThan(255);
    // Teal for a few, red for the busiest cell.
    expect(few[1]).toBeGreaterThan(few[0]);
    expect(most[0]).toBeGreaterThan(most[1]);
  });

  it("reads counts on a log scale, so a path walked a few times still shows beside the till", () => {
    expect(heatLevel(0, 2334)).toBe(0);
    expect(heatLevel(2334, 2334)).toBe(1);
    expect(heatLevel(4, 2334)).toBeGreaterThan(0.2);
    expect(heatLevel(21, 2334)).toBeGreaterThan(heatLevel(4, 2334));
    expect(heatLevel(5, 0)).toBe(0);
  });

  it("turns the grid into one pixel per cell", () => {
    const grid = { key: "nvr:3", since: "", gw: 3, gh: 2, max: 10, cells: [0, 1, 10, 0, 0, 5] };
    const pixels = heatPixels(grid);
    expect(pixels.length).toBe(3 * 2 * 4);
    expect(pixels[3]).toBe(0);
    expect(pixels[2 * 4 + 3]).toBeGreaterThan(pixels[1 * 4 + 3]!);
    expect([...heatPixels({ ...grid, max: 0, cells: [0, 0, 0, 0, 0, 0] })].every((v) => v === 0)).toBe(true);
  });

  it("checks the box's answer", () => {
    expect(isHeatGrid({ gw: 48, gh: 27, cells: new Array(48 * 27).fill(0), max: 0 })).toBe(true);
    expect(isHeatGrid({ gw: 48, gh: 27, cells: [1, 2, 3] })).toBe(false);
    expect(isHeatGrid({ gw: 0, gh: 27, cells: [] })).toBe(false);
    expect(isHeatGrid(null)).toBe(false);
  });
});

describe("the wall on one screen", () => {
  it("fits 24 cameras on a 1440×900 screen in six columns", () => {
    const fit = fitGrid(24, 1150, 520, { gap: 10 });
    expect(fit).toMatchObject({ cols: 6, rows: 4, fits: true });
    expect(fit.tile).toBeGreaterThanOrEqual(180);
    expect(fit.rows * (fit.tile / (16 / 9)) + 30).toBeLessThanOrEqual(520);
  });

  it("makes the tiles as large as the screen allows", () => {
    expect(fitGrid(4, 1200, 700, { gap: 10 }).cols).toBe(2);
    expect(fitGrid(1, 1200, 700, { gap: 10 }).cols).toBe(1);
    const tall = fitGrid(24, 1650, 760, { gap: 10 });
    expect(tall.cols).toBe(6);
    expect(tall.width).toBeLessThanOrEqual(1650);
  });

  it("stops shrinking at a readable size and scrolls on a small screen", () => {
    const phone = fitGrid(24, 360, 500, { gap: 8, minTile: 150, maxCols: 2 });
    expect(phone.cols).toBe(2);
    expect(phone.tile).toBeGreaterThanOrEqual(150);
    expect(phone.fits).toBe(false);
  });
});
