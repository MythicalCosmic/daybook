/**
 * A small live picture drawn on one canvas: the camera's frame, its zones, the trails, a rounded
 * box on every person and the label pills, in one pass. The wall of 24 cameras at 8 pictures a
 * second uses this: an <img> per frame and an SVG and pills updated in the page cost the browser
 * far more (every picture is loaded like a file, every box is a change to lay out and paint)
 * than drawing it. It looks the same as LiveFrame's SVG overlay: the same colours, line widths,
 * dashes and pills (laid out by lib/labels.ts in CSS pixels).
 */
import type { Point, ZoneKind } from "../types";
import { insideArrow } from "./geometry";
import { ZONE_COLOR } from "./look";

export interface CanvasZone {
  kind: ZoneKind;
  points: Point[];
  in?: "left" | "right";
}

export interface CanvasPerson {
  /** Normalized x, y, w, h. */
  x: number;
  y: number;
  w: number;
  h: number;
  color: string;
  stroke: string;
  opacity: number;
}

export interface CanvasTrail {
  /** Normalized points, oldest first. */
  points: Array<[number, number]>;
  color: string;
  opacity: number;
  /** CSS px. */
  width: number;
}

export interface CanvasPill {
  /** CSS px, as lib/labels.ts placed it. */
  x: number;
  y: number;
  w: number;
  h: number;
  text: string;
  color: string;
  textColor: string;
  opacity: number;
  ring: string | null;
  leader: { x1: number; y1: number; x2: number; y2: number } | null;
}

export interface CanvasScene {
  picture: CanvasImageSource | null;
  /** The day's heat, already drawn soft at the tile's size (lib/heat.ts). */
  heat?: CanvasImageSource | null;
  /** The tile in CSS px and the device pixel ratio the canvas is drawn at. */
  w: number;
  h: number;
  dpr: number;
  zones: readonly CanvasZone[];
  zonesVisible: boolean;
  trails: readonly CanvasTrail[];
  people: readonly CanvasPerson[];
  pills: readonly CanvasPill[];
  compact: boolean;
  font: string;
}

let hatch: CanvasPattern | null | undefined;
function hatchPattern(ctx: CanvasRenderingContext2D): CanvasPattern | null {
  if (hatch !== undefined) return hatch;
  try {
    const tile = document.createElement("canvas");
    tile.width = tile.height = 14;
    const t = tile.getContext("2d")!;
    t.fillStyle = "#090909";
    t.fillRect(0, 0, 14, 14);
    t.strokeStyle = "rgba(255,255,255,0.09)";
    t.lineWidth = 5;
    t.beginPath();
    t.moveTo(-4, 18);
    t.lineTo(18, -4);
    t.stroke();
    hatch = ctx.createPattern(tile, "repeat");
  } catch {
    hatch = null;
  }
  return hatch;
}

function roundRect(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number): void {
  const radius = Math.max(0, Math.min(r, w / 2, h / 2));
  ctx.beginPath();
  if (typeof ctx.roundRect === "function") ctx.roundRect(x, y, w, h, radius);
  else ctx.rect(x, y, w, h);
}

function polygon(ctx: CanvasRenderingContext2D, points: readonly Point[], W: number, H: number, close = true): void {
  ctx.beginPath();
  points.forEach(([x, y], i) => (i ? ctx.lineTo(x * W, y * H) : ctx.moveTo(x * W, y * H)));
  if (close) ctx.closePath();
}

export function drawCanvasFrame(ctx: CanvasRenderingContext2D, scene: CanvasScene): void {
  const { dpr } = scene;
  const W = scene.w * dpr;
  const H = scene.h * dpr;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.globalAlpha = 1;
  ctx.fillStyle = "#0f0d0b";
  ctx.fillRect(0, 0, W, H);
  if (scene.picture) ctx.drawImage(scene.picture, 0, 0, W, H);
  if (scene.heat) {
    ctx.save();
    ctx.globalAlpha = 0.62;
    ctx.globalCompositeOperation = "screen";
    ctx.drawImage(scene.heat, 0, 0, W, H);
    ctx.restore();
  }
  const px = (v: number) => v * dpr;

  // Zones: soft tints with dashed edges, a hatched mask, the entrance line with its arrow.
  if (scene.zonesVisible) {
    for (const zone of scene.zones) {
      if (zone.kind === "mask") {
        polygon(ctx, zone.points, W, H);
        const pattern = hatchPattern(ctx);
        ctx.fillStyle = pattern ?? "#090909";
        ctx.fill();
        ctx.setLineDash([px(6), px(5)]);
        ctx.lineWidth = px(1.25);
        ctx.strokeStyle = "rgba(255,255,255,0.4)";
        ctx.stroke();
        ctx.setLineDash([]);
      } else if (zone.kind === "line" && zone.points.length === 2) {
        polygon(ctx, zone.points, W, H, false);
        ctx.lineCap = "round";
        ctx.lineWidth = px(5);
        ctx.strokeStyle = "rgba(0,0,0,0.45)";
        ctx.stroke();
        ctx.setLineDash([px(10), px(7)]);
        ctx.lineWidth = px(2.25);
        ctx.strokeStyle = "#ffffff";
        ctx.stroke();
        ctx.setLineDash([]);
        const { from, to } = insideArrow(zone.points[0]!, zone.points[1]!, zone.in ?? "left", { w: scene.w, h: scene.h }, scene.compact ? 34 : 46);
        const [x1, y1, x2, y2] = [from[0] * W, from[1] * H, to[0] * W, to[1] * H];
        ctx.lineWidth = px(2.5);
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
        const angle = Math.atan2(y2 - y1, x2 - x1);
        const head = px(scene.compact ? 6 : 8);
        ctx.fillStyle = "#ffffff";
        ctx.beginPath();
        ctx.moveTo(x2 + Math.cos(angle) * head * 0.4, y2 + Math.sin(angle) * head * 0.4);
        ctx.lineTo(x2 - Math.cos(angle - 0.55) * head, y2 - Math.sin(angle - 0.55) * head);
        ctx.lineTo(x2 - Math.cos(angle + 0.55) * head, y2 - Math.sin(angle + 0.55) * head);
        ctx.closePath();
        ctx.fill();
      } else {
        const color = ZONE_COLOR[zone.kind];
        polygon(ctx, zone.points, W, H);
        ctx.globalAlpha = 0.1;
        ctx.fillStyle = color;
        ctx.fill();
        ctx.globalAlpha = 0.8;
        ctx.setLineDash([px(7), px(6)]);
        ctx.lineWidth = px(1.5);
        ctx.strokeStyle = color;
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.globalAlpha = 1;
      }
    }
  }

  // Trails under the boxes.
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  for (const trail of scene.trails) {
    if (trail.points.length < 2) continue;
    ctx.globalAlpha = trail.opacity;
    ctx.strokeStyle = trail.color;
    ctx.lineWidth = px(trail.width);
    ctx.beginPath();
    trail.points.forEach(([x, y], i) => (i ? ctx.lineTo(x * W, y * H) : ctx.moveTo(x * W, y * H)));
    ctx.stroke();
  }
  ctx.globalAlpha = 1;

  // A rounded box on every person: a dark edge first so it reads on any picture.
  for (const person of scene.people) {
    const x = person.x * W;
    const y = person.y * H;
    const w = person.w * W;
    const h = person.h * H;
    // LiveFrame's rx is in a 1000-wide view box stretched over the picture.
    const r = Math.min((scene.compact ? 8 : 12) * (W / 1000), w * 0.14);
    ctx.globalAlpha = person.opacity;
    roundRect(ctx, x, y, w, h, r);
    ctx.lineWidth = px(scene.compact ? 3.5 : 5);
    ctx.strokeStyle = "rgba(0,0,0,0.38)";
    ctx.stroke();
    ctx.globalAlpha = person.opacity * 0.08;
    ctx.fillStyle = person.color;
    ctx.fill();
    ctx.globalAlpha = person.opacity;
    ctx.lineWidth = px(scene.compact ? 1.5 : 2.25);
    ctx.strokeStyle = person.stroke;
    ctx.stroke();
  }
  ctx.globalAlpha = 1;

  // Label pills, with a leader when moved away from their box.
  ctx.font = scene.font;
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  for (const pill of scene.pills) {
    ctx.globalAlpha = pill.opacity;
    if (pill.leader) {
      const { x1, y1, x2, y2 } = pill.leader;
      ctx.lineCap = "round";
      ctx.strokeStyle = "rgba(10,8,6,0.6)";
      ctx.lineWidth = px(3.5);
      ctx.beginPath();
      ctx.moveTo(px(x1), px(y1));
      ctx.lineTo(px(x2), px(y2));
      ctx.stroke();
      ctx.strokeStyle = "rgba(255,255,255,0.92)";
      ctx.lineWidth = px(1.5);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(px(x2), px(y2), px(3.25), 0, Math.PI * 2);
      ctx.fillStyle = pill.ring ?? pill.color;
      ctx.fill();
    }
    roundRect(ctx, px(pill.x), px(pill.y), px(pill.w), px(pill.h), px(pill.h / 2));
    ctx.fillStyle = pill.ring ? "rgba(16,13,10,0.88)" : "rgba(16,13,10,0.8)";
    ctx.fill();
    if (pill.ring) {
      ctx.lineWidth = px(1.5);
      ctx.strokeStyle = pill.ring;
      ctx.stroke();
    }
    const dot = px(3);
    const left = px(pill.x) + px(scene.compact ? 6 : 8);
    const mid = px(pill.y + pill.h / 2);
    ctx.beginPath();
    ctx.arc(left + dot, mid, dot, 0, Math.PI * 2);
    ctx.fillStyle = pill.color;
    ctx.fill();
    ctx.fillStyle = pill.textColor;
    ctx.fillText(pill.text, left + dot * 2 + px(scene.compact ? 5 : 6), mid + px(0.5));
  }
  ctx.globalAlpha = 1;
}
