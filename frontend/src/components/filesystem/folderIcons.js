// Where the folder icons sit in the file manager's icon view. Positions are
// saved in a 48-column layout, 12 icons to a row, which suits a wide page. In
// a narrow one (the dashboard card) a twelfth of the width is a sliver, so the
// same folders are shown packed, in reading order, as many to a row as fit.

export const ICON_COLS = 4;
export const ICON_ROWS = 4;
const SAVED_PER_ROW = 12;
const MIN_ICON_PX = 100;

/** Icons to a row at this width, or null when the saved positions fit as they are. */
export function iconsPerRow(width) {
  if (width / SAVED_PER_ROW >= MIN_ICON_PX) return null;
  return Math.max(1, Math.floor(width / MIN_ICON_PX));
}

const readingOrder = (layout) => [...layout].sort((a, b) => a.y - b.y || a.x - b.x);

const placed = (layout, perRow, w) =>
  layout.map((item, n) => ({
    ...item, w, h: ICON_ROWS, minW: w, minH: ICON_ROWS,
    x: (n % perRow) * w, y: Math.floor(n / perRow) * ICON_ROWS,
  }));

/** The saved layout as a narrow page shows it: one column to an icon. */
export const packIcons = (saved, perRow) => placed(readingOrder(saved), perRow, 1);

/** The layout to save after `moved` was dropped among packed icons. */
export function savedAfterDrop(saved, moved, perRow) {
  const order = readingOrder(saved);
  const icon = order.find((item) => item.i === moved.i);
  if (!icon) return saved;
  const rest = order.filter((item) => item !== icon);
  const slot = Math.round(moved.y / ICON_ROWS) * perRow + moved.x;
  rest.splice(Math.max(0, Math.min(rest.length, slot)), 0, icon);
  return placed(rest, SAVED_PER_ROW, ICON_COLS);
}
