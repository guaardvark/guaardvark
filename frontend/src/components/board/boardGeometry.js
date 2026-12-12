// Layout arithmetic shared by every card board (Dashboard, Notes). A board is a
// react-grid-layout grid of many narrow columns on which cards are placed
// freely; `grid` below is LayoutContext's gridSettings.

/** A card's title bar, in px: what a minimized card shows. */
export const CARD_BAR_PX = 30;

/** Width of the bars the stacked presets place down the right edge, in px. */
export const BAR_PRESET_WIDTH_PX = 300;

/** A compact-preset card is this fraction of a default card. */
export const COMPACT_SCALE = 0.71;

/**
 * Grid rows a title bar needs. The drag placeholder is the grid cell, so a
 * minimized card has to occupy only its bar. Matches react-grid-layout's pixel
 * height: rows * rowHeight + (rows - 1) * margin.
 */
export function barRows(rowHeight, margin, barPx = CARD_BAR_PX) {
  let rows = 1;
  while (rows < 12) {
    const px = Math.round(rowHeight * rows + Math.max(0, rows - 1) * margin);
    if (px >= barPx) return rows;
    rows += 1;
  }
  return rows;
}

/**
 * Compact preset: smaller cards in reading order, as many per row as fit.
 * @param {string[]} ids  cards in the order to place them
 * @param {object} grid   gridSettings
 * @param {number} width  board width in px
 * @param {object} [itemProps]  extra props for every item (e.g. isResizable)
 */
export function compactPreset(ids, grid, width, itemProps = {}) {
  const w = Math.round(grid.cardGridW * COMPACT_SCALE);
  const h = Math.round(grid.cardGridH * COMPACT_SCALE);
  const perRow = Math.max(1, Math.floor(width / (w * (width / grid.COLS_COUNT))));
  return ids.map((id, idx) => ({
    i: id,
    x: (idx % perRow) * w,
    y: Math.floor(idx / perRow) * h,
    w,
    h,
    minW: grid.cardMinGridW,
    isDraggable: true,
    isResizable: true,
    ...itemProps,
  }));
}

/**
 * Every card as an equal tile, in reading order, inside `screenRows` rows: the
 * whole board on one screen. As many tiles go across as stay `minTilePx` wide,
 * the rows are evened out, and a short last row is widened to fill the board.
 * @param {Array} items       layout items in the order to place them
 * @param {number} cols       grid columns
 * @param {number} screenRows grid rows that are on screen
 * @param {number} widthPx    board width in px
 */
export function fitScreenLayout(items, cols, screenRows, widthPx, minTilePx = 240) {
  const count = items.length;
  if (!count || !(screenRows > 0)) return items;
  const across = Math.max(1, Math.min(count, Math.floor(widthPx / minTilePx)));
  const rows = Math.ceil(count / across);
  const perRow = Math.ceil(count / rows);
  const h = Math.max(1, Math.floor(screenRows / rows));
  return items.map((item, idx) => {
    const row = Math.floor(idx / perRow);
    const inRow = Math.min(perRow, count - row * perRow);
    const col = idx % perRow;
    const w = Math.floor(cols / inRow);
    // The last tile of a row takes the columns the division left over.
    const width = col === inRow - 1 ? cols - w * col : w;
    return { ...item, x: col * w, y: row * h, w: width, h, minW: Math.min(item.minW ?? width, width), minH: Math.min(item.minH ?? h, h) };
  });
}

/**
 * Bars preset: one bar per card stacked down the right edge of the board.
 * @param {number} barPx  the height each bar's slot is given, in px
 */
export function barsPreset(ids, grid, width, barPx, itemProps = {}) {
  const colPx = width / grid.COLS_COUNT;
  const w = Math.round(BAR_PRESET_WIDTH_PX / colPx);
  const h = Math.round(barPx / grid.ROW_HEIGHT_PX);
  const x = Math.max(0, grid.COLS_COUNT - w);
  return ids.map((id, idx) => ({
    i: id,
    x,
    y: idx * h,
    w,
    h,
    minW: grid.cardMinGridW,
    isDraggable: true,
    isResizable: true,
    ...itemProps,
  }));
}

/**
 * The layout handed to the grid for a stored one: a minimized card is given
 * the height of its bar (its stored height is what it opens to again), and no
 * item's minimum exceeds its size, which the grid warns about.
 */
export function gridLayout(layout, minimized, rows) {
  return layout.map((item) => {
    if (minimized?.[item.i]) {
      return { ...item, h: rows, minH: rows, maxH: rows, minW: Math.min(item.minW ?? 1, item.w) };
    }
    return { ...item, minW: Math.min(item.minW ?? 1, item.w), minH: Math.min(item.minH ?? 1, item.h) };
  });
}

const collide = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

// Two cards overlapping by no more than this share of the narrower one are
// neighbours whose edges cross, not one card laid on another.
const SLIVER = 1 / 4;

/**
 * Reading order: rows from the top, each left to right. A card belongs to the
 * row of the highest card left when it starts in that card's top quarter.
 */
function readingOrder(layout) {
  const rest = [...layout].sort((a, b) => a.y - b.y || a.x - b.x);
  const out = [];
  while (rest.length) {
    const head = rest[0];
    const row = rest.filter((item) => item.y < head.y + head.h / 4).sort((a, b) => a.x - b.x || a.y - b.y);
    out.push(...row);
    row.forEach((item) => rest.splice(rest.indexOf(item), 1));
  }
  return out;
}

/**
 * A layout in which no two cards cover each other. Cards are settled in reading
 * order, after the card named in `keep` (the one a person has just placed, which
 * stays where it was put). One that would land on a card already settled steps sideways off it
 * when only their edges cross and the place beside it is free; otherwise it
 * drops straight down to the first free place, keeping its column. Sizes are
 * never changed. A stored layout can hold overlaps the grid never resolves by
 * itself: saved while cards could be piled up, a card added since the save
 * taking its default place, a minimized card opening over its neighbours.
 *
 * Takes the heights the grid draws (see gridLayout). Items keep their order,
 * and the same array comes back when nothing had to move.
 * @param {number} cols  the board's column count; a sideways step stays inside it
 * @param {string} [keep]  id of the card that is not to move
 */
export function resolveOverlaps(layout, cols, keep) {
  const settled = [];
  const moved = new Map();
  const firstHit = (at) => settled.find((other) => collide(at, other));
  const ordered = readingOrder(layout);
  [...ordered.filter((item) => item.i === keep), ...ordered.filter((item) => item.i !== keep)].forEach((item) => {
    let at = item;
    for (let hit = firstHit(at); hit; hit = firstHit(at)) {
      const crossing = Math.min(at.x + at.w, hit.x + hit.w) - Math.max(at.x, hit.x);
      const toRight = at.x + at.w / 2 >= hit.x + hit.w / 2;
      const beside = { ...at, x: toRight ? hit.x + hit.w : hit.x - at.w };
      const fits = beside.x >= 0 && beside.x + beside.w <= cols && !firstHit(beside);
      at = crossing <= Math.min(at.w, hit.w) * SLIVER && fits ? beside : { ...at, y: hit.y + hit.h };
    }
    settled.push(at);
    if (at !== item) moved.set(item, at);
  });
  return moved.size ? layout.map((item) => moved.get(item) || item) : layout;
}

/**
 * The stored layout after the grid reports a drag or resize. Each reported item
 * keeps its stored props and takes the new place and width; it takes the new
 * height too unless it was minimized, because the grid only ever saw its bar.
 * @param {Array} reported  the grid's layout
 * @param {Array} stored    the layout before the gesture
 * @param {Record<string, boolean>} minimized  flags as the gesture began
 */
export function mergeReported(reported, stored, minimized) {
  const before = new Map((stored || []).map((item) => [item.i, item]));
  return reported
    .filter((item) => item && item.i)
    .map((item) => {
      const was = before.get(item.i);
      if (!was) return item;
      const next = { ...was, x: item.x, y: item.y, w: item.w };
      if (!minimized?.[item.i]) next.h = item.h;
      return next;
    });
}


/**
 * `next` with the stored item kept for every card the gesture left where it was
 * shown. A board can show a card somewhere other than its stored place (pulled
 * up to stay on screen); a gesture on another card must not write that back.
 * Returns `stored` itself when no card changed.
 * @param {Array} next    the layout after the gesture (see mergeReported)
 * @param {Array} shown   the layout the board was showing when it began
 * @param {Array} stored  the stored layout before the gesture
 */
export function keepUntouched(next, shown, stored) {
  const shownById = new Map(shown.map((item) => [item.i, item]));
  const storedById = new Map(stored.map((item) => [item.i, item]));
  let changed = next.length !== stored.length;
  const out = next.map((item, idx) => {
    const was = storedById.get(item.i);
    const at = shownById.get(item.i);
    // A minimized card's height is not the grid's to report; it keeps the stored one.
    if (was && at && item.x === at.x && item.y === at.y && item.w === at.w && (item.h === at.h || item.h === was.h)) {
      if (stored[idx] !== was) changed = true;
      return was;
    }
    changed = true;
    return item;
  });
  return changed ? out : stored;
}

/**
 * How a board of card-sized cells behaves at the current width. The grid has a
 * fixed column count and a responsive pixel width, so on a narrow board every
 * card would shrink in proportion. Once a card `targetCols` wide would render
 * under `minCardPx`, the board is narrow and is shown re-packed instead (see
 * repackRows) at `cardsPerRow` cards a row, each at least `minCardPx` wide.
 */
export function narrowReflow(grid, width, targetCols, minCardPx = 300) {
  const { COLS_COUNT, CARD_MARGIN_PX, CONTAINER_PADDING_PX } = grid;
  // react-grid-layout's own geometry. colWidth can be negative with this many
  // columns; it nets out positive once the margins inside a card are added.
  const colPx = COLS_COUNT > 0 ? (width - CARD_MARGIN_PX * (COLS_COUNT - 1) - CONTAINER_PADDING_PX * 2) / COLS_COUNT : 0;
  const cardPx = (span) => colPx * span + Math.max(0, span - 1) * CARD_MARGIN_PX;
  let cardsPerRow = 1;
  for (let n = 2; n <= 8; n += 1) {
    if (cardPx(Math.floor(COLS_COUNT / n)) >= minCardPx) cardsPerRow = n;
    else break;
  }
  return { isNarrow: width > 0 && cardPx(targetCols) < minCardPx, cardsPerRow };
}

/**
 * A layout re-packed into equal columns in reading order, each row as tall as
 * its tallest card. Items are locked: this view is derived from the stored
 * layout and is not something to drag.
 */
export function repackRows(layout, cols, cardsPerRow, fallbackH) {
  const ordered = [...layout].sort((a, b) => a.y - b.y || a.x - b.x);
  const span = Math.floor(cols / cardsPerRow);
  const out = [];
  let y = 0;
  for (let i = 0; i < ordered.length; i += cardsPerRow) {
    const row = ordered.slice(i, i + cardsPerRow);
    const rowH = row.reduce((max, item) => Math.max(max, item.h || fallbackH), 0);
    row.forEach((item, c) =>
      out.push({ ...item, x: c * span, y, w: span, h: item.h, minW: 1, isDraggable: false, isResizable: false }),
    );
    y += rowH;
  }
  return out;
}

/**
 * repackRows as a starting arrangement instead of a locked view: the cards land
 * in the same equal columns and are then free to move and resize. A minimized
 * card counts as its bar (`barH` rows) when rows are packed and keeps the
 * height it opens to.
 */
export function repackFree(layout, minimized, barH, cols, cardsPerRow, fallbackH) {
  const stored = new Map(layout.map((item) => [item.i, item]));
  const drawn = layout.map((item) => (minimized?.[item.i] ? { ...item, h: barH } : item));
  return repackRows(drawn, cols, cardsPerRow, fallbackH).map((item) => {
    const { minH: _minH, maxH: _maxH, ...rest } = item;
    return { ...rest, h: stored.get(item.i).h, isDraggable: true, isResizable: true };
  });
}

const TILE_ORDERS = [
  (a, b) => b.h - a.h || b.w - a.w,
  (a, b) => b.w * b.h - a.w * a.h || b.h - a.h,
  (a, b) => b.w - a.w || b.h - a.h,
  (a, b) => a.item.y - b.item.y || a.item.x - b.item.x,
];

// Each box goes to the highest free place, leftmost among equals, against the
// board's edge or the cards already down.
function packBoxes(boxes, cols) {
  const placed = [];
  for (const box of boxes) {
    const xs = [0, ...placed.map((p) => p.x + p.w)];
    const ys = [0, ...placed.map((p) => p.y + p.h)];
    let best = null;
    for (const y of ys) {
      for (const x of xs) {
        if (x + box.w > cols) continue;
        if (best && (y > best.y || (y === best.y && x >= best.x))) continue;
        const at = { ...box, x, y };
        if (!placed.some((other) => collide(at, other))) best = at;
      }
    }
    placed.push(best || { ...box, x: 0, y: layoutBottom(placed) });
  }
  return placed;
}

/**
 * The cards fitted together like a puzzle from the top left, every one at the
 * size it has. Several placing orders are tried (tallest first, largest first,
 * widest first, as they lie now) and the best result kept: the one with the
 * fewest cards reaching below the screen, then the shortest board, then the
 * least movement from where the cards were.
 * @param {number} cols  the board's column count
 * @param {number} [screenRows]  grid rows visible without scrolling; 0 when unknown
 * @param {(item: object) => number} [heightOf]  the height a card is drawn at (a minimized card's bar)
 */
export function tileLayout(layout, cols, screenRows = 0, heightOf = (item) => item.h) {
  if (!layout.length) return layout;
  const boxes = layout.map((item) => ({ item, w: Math.min(item.w, cols), h: heightOf(item) }));
  let best = null;
  for (const order of TILE_ORDERS) {
    const placed = packBoxes([...boxes].sort(order), cols);
    const score = [
      screenRows > 0 ? placed.filter((p) => p.y + p.h > screenRows).length : 0,
      layoutBottom(placed),
      placed.reduce((sum, p) => sum + Math.abs(p.x - p.item.x) + Math.abs(p.y - p.item.y), 0),
    ];
    const differs = best ? score.findIndex((value, i) => value !== best.score[i]) : 0;
    const better = !best || (differs >= 0 && score[differs] < best.score[differs]);
    if (better) best = { placed, score };
  }
  const at = new Map(best.placed.map((p) => [p.item, p]));
  return layout.map((item) => ({ ...item, x: at.get(item).x, y: at.get(item).y }));
}

/**
 * Row height and vertical gap that make `rows` grid rows fill `availPx`, so a
 * board's whole arrangement is on screen at once. The gap shrinks with the
 * rows (never over `marginPx`), so a short screen still gets usable rows.
 * Null when there is no room to measure or the rows would be under `minUnitPx`
 * (row plus gap), where a scrolling board reads better than a crushed one.
 * Matches react-grid-layout: rows * rowHeight + (rows - 1) * gap + 2 * padding.
 */
export function fitRows(availPx, rows, paddingPx, marginPx, minUnitPx = 5) {
  if (!(availPx > 0) || !(rows > 0)) return null;
  const roughUnit = (availPx - 2 * paddingPx + marginPx) / rows;
  const marginY = Math.min(marginPx, Math.max(2, Math.round(roughUnit * 0.4)));
  const unit = (availPx - 2 * paddingPx + marginY) / rows;
  if (unit < minUnitPx || unit - marginY <= 0) return null;
  return { rowHeight: unit - marginY, marginY };
}

/** The lowest row any item reaches. */
export function layoutBottom(items) {
  return items.reduce((max, item) => Math.max(max, (item.y || 0) + (item.h || 0)), 0);
}

/**
 * A layout kept inside `rows` rows: a card taller than the board is cut to it,
 * and one reaching below the last row moves up until it ends there. Cards may
 * then cover each other, which beats one sitting off the screen. A minimized
 * card is placed by its bar (`barH` rows), so a bar stays where it was put
 * however tall the card it opens to.
 */
export function clampToRows(layout, rows, minimized, barH = 1) {
  let changed = false;
  const out = layout.map((item) => {
    const h = Math.min(item.h, rows);
    const drawn = minimized?.[item.i] ? Math.min(barH, h) : h;
    const y = Math.max(0, Math.min(item.y, rows - drawn));
    if (h === item.h && y === item.y) return item;
    changed = true;
    return { ...item, h, y };
  });
  return changed ? out : layout;
}

/** The mode after `mode` in `modes`, wrapping round. */
export function nextMode(modes, mode) {
  return modes[(modes.indexOf(mode) + 1) % modes.length];
}

/**
 * Layouts saved before minimizing left a card's size alone hold a minimized
 * card at its shrunk height (often pinned there with minH/maxH), with the size
 * it opens to kept beside the layout in `originalDimensions`. Put those sizes
 * back on the items and lift the pins.
 * @param {(item: object) => object} [fallback]  size for a minimized card with no kept size
 */
export function restoreMinimizedSizes(layout, minimized, originalDimensions, fallback) {
  const kept = originalDimensions && typeof originalDimensions === "object" ? originalDimensions : {};
  return layout.map((item) => {
    if (!minimized?.[item.i]) return item;
    const size = kept[item.i] || fallback?.(item);
    if (!size) return item;
    const { minH: _minH, maxH: _maxH, ...rest } = item;
    const pinned = item.maxH !== undefined && item.maxH === item.minH;
    return { ...(pinned ? rest : item), w: size.w ?? item.w, h: size.h ?? item.h };
  });
}
