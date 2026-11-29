/**
 * The camera wall "on one screen": how many columns make every camera as big as possible while
 * the whole wall fits the space left on the screen (16:9 tiles). With too many cameras for the
 * screen, tiles stop shrinking at a readable size and the wall scrolls.
 */
export interface GridFit {
  cols: number;
  rows: number;
  /** Tile width in px. */
  tile: number;
  /** The wall's width in px (tiles and gaps): narrower than the space when the height decides. */
  width: number;
  /** The wall fits the height without scrolling. */
  fits: boolean;
}

export interface GridOptions {
  gap?: number;
  aspect?: number;
  /** Below this a tile is too small to read; the wall scrolls instead. */
  minTile?: number;
  maxCols?: number;
}

export function fitGrid(n: number, width: number, height: number, options: GridOptions = {}): GridFit {
  const gap = options.gap ?? 12;
  const aspect = options.aspect ?? 16 / 9;
  const minTile = options.minTile ?? 168;
  const maxCols = Math.max(1, options.maxCols ?? 8);
  const count = Math.max(1, Math.floor(n));
  const room = Math.max(1, width);
  const tall = Math.max(1, height);
  let best: GridFit | null = null;
  for (let cols = 1; cols <= Math.min(count, maxCols); cols++) {
    const rows = Math.ceil(count / cols);
    const byWidth = (room - gap * (cols - 1)) / cols;
    const byHeight = ((tall - gap * (rows - 1)) / rows) * aspect;
    const tile = Math.floor(Math.min(byWidth, byHeight));
    if (tile <= 0) continue;
    if (!best || tile > best.tile) best = { cols, rows, tile, width: cols * tile + gap * (cols - 1), fits: true };
  }
  if (best && best.tile >= minTile) return best;
  // Too many for the screen: the most columns that keep tiles readable, and scroll.
  let cols = Math.max(1, Math.min(count, maxCols, Math.floor((room + gap) / (minTile + gap))));
  const tile = Math.floor((room - gap * (cols - 1)) / cols);
  cols = Math.max(1, cols);
  const rows = Math.ceil(count / cols);
  return { cols, rows, tile, width: cols * tile + gap * (cols - 1), fits: rows * (tile / aspect) + gap * (rows - 1) <= tall };
}
