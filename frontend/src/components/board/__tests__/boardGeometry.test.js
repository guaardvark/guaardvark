import { describe, it, expect } from "vitest";
import {
  barRows,
  barsPreset,
  clampToRows,
  compactPreset,
  fitRows,
  gridLayout,
  keepUntouched,
  mergeReported,
  narrowReflow,
  nextMode,
  repackFree,
  repackRows,
  resolveOverlaps,
  tileLayout,
} from "../boardGeometry";

const grid = {
  CONTAINER_PADDING_PX: 4,
  CARD_MARGIN_PX: 8,
  COLS_COUNT: 175,
  ROW_HEIGHT_PX: 10,
  cardGridW: 35,
  cardGridH: 49,
  cardMinGridW: 30,
};

describe("board geometry", () => {
  it("gives a minimized card the fewest rows that hold its 40px bar", () => {
    // 3 rows of 10px with two 8px margins between them is 46px.
    expect(barRows(10, 8)).toBe(3);
    expect(barRows(40, 8)).toBe(1);
  });

  it("packs the compact preset in reading order at 0.71 of a card", () => {
    const layout = compactPreset(["a", "b", "c", "d", "e", "f", "g", "h"], grid, 1750);
    expect(layout[0]).toMatchObject({ i: "a", x: 0, y: 0, w: 25, h: 35, minW: 30, isResizable: true });
    // 1750px over 250px cards is seven a row; the eighth starts the next row.
    expect(layout[6]).toMatchObject({ x: 150, y: 0 });
    expect(layout[7]).toMatchObject({ x: 0, y: 35 });
    expect(compactPreset(["a"], grid, 1750, { isResizable: false })[0].isResizable).toBe(false);
  });

  it("stacks the bars preset down the right edge, 300px wide", () => {
    const layout = barsPreset(["a", "b"], grid, 1750, 50);
    expect(layout).toMatchObject([
      { i: "a", x: 145, y: 0, w: 30, h: 5 },
      { i: "b", x: 145, y: 5, w: 30, h: 5 },
    ]);
    expect(barsPreset(["a", "b"], grid, 1750, 150)[1]).toMatchObject({ y: 15, h: 15 });
  });

  it("shows a minimized card at bar height and never a minimum above the size", () => {
    const stored = [
      { i: "a", x: 0, y: 0, w: 35, h: 49, minW: 30 },
      { i: "b", x: 40, y: 0, w: 20, h: 12, minW: 30, minH: 18 },
    ];
    const shown = gridLayout(stored, { a: true }, 3);
    expect(shown[0]).toMatchObject({ i: "a", w: 35, h: 3, minH: 3, maxH: 3 });
    expect(shown[1]).toMatchObject({ i: "b", h: 12, minW: 20, minH: 12 });
    expect(stored[0].h).toBe(49);
  });

  it("keeps a minimized card's stored height when the grid reports its bar", () => {
    const stored = [
      { i: "a", x: 0, y: 0, w: 35, h: 49, minW: 30 },
      { i: "b", x: 40, y: 0, w: 35, h: 49, minW: 30 },
    ];
    const reported = [
      { i: "a", x: 5, y: 6, w: 35, h: 3, minH: 3, maxH: 3 },
      { i: "b", x: 40, y: 0, w: 50, h: 20 },
    ];
    expect(mergeReported(reported, stored, { a: true })).toEqual([
      { i: "a", x: 5, y: 6, w: 35, h: 49, minW: 30 },
      { i: "b", x: 40, y: 0, w: 50, h: 20, minW: 30 },
    ]);
  });

  it("calls a board narrow once a card would render under 300px, and says how many fit a row", () => {
    expect(narrowReflow(grid, 1750, 35).isNarrow).toBe(false);
    const phone = narrowReflow(grid, 700, 35);
    expect(phone.isNarrow).toBe(true);
    expect(phone.cardsPerRow).toBe(2);
    expect(narrowReflow(grid, 0, 35).isNarrow).toBe(false);
  });

  it("re-packs rows in reading order, each row as tall as its tallest card, and locks them", () => {
    const layout = [
      { i: "c", x: 0, y: 50, w: 35, h: 10 },
      { i: "a", x: 0, y: 0, w: 35, h: 20 },
      { i: "b", x: 40, y: 0, w: 35, h: 30 },
    ];
    expect(repackRows(layout, 175, 2, 49)).toEqual([
      { i: "a", x: 0, y: 0, w: 87, h: 20, minW: 1, isDraggable: false, isResizable: false },
      { i: "b", x: 87, y: 0, w: 87, h: 30, minW: 1, isDraggable: false, isResizable: false },
      { i: "c", x: 0, y: 30, w: 87, h: 10, minW: 1, isDraggable: false, isResizable: false },
    ]);
  });

  it("steps a card sideways when only its edges cross its neighbours", () => {
    const layout = [
      { i: "photos", x: 0, y: 0, w: 55, h: 78 },
      { i: "settings", x: 53, y: 7, w: 55, h: 78 },
      { i: "result", x: 104, y: 0, w: 65, h: 78 },
    ];
    expect(resolveOverlaps(layout, 175)).toEqual([
      layout[0],
      { i: "settings", x: 55, y: 7, w: 55, h: 78 },
      { i: "result", x: 110, y: 0, w: 65, h: 78 },
    ]);
  });

  it("drops a card laid on another to the first free place under it", () => {
    const layout = [
      { i: "active", x: 0, y: 0, w: 107, h: 49 },
      { i: "templates", x: 110, y: 0, w: 65, h: 45 },
      { i: "history", x: 58, y: 27, w: 57, h: 22 },
    ];
    expect(resolveOverlaps(layout, 175)).toEqual([layout[0], layout[1], { i: "history", x: 58, y: 49, w: 57, h: 22 }]);
  });

  it("drops a card whose sideways step would leave the board", () => {
    const layout = [
      { i: "a", x: 0, y: 0, w: 90, h: 40 },
      { i: "b", x: 88, y: 0, w: 87, h: 40 },
    ];
    expect(resolveOverlaps(layout, 175)).toEqual([layout[0], { i: "b", x: 88, y: 40, w: 87, h: 40 }]);
  });

  it("keeps the list in its order, which is how cards stack", () => {
    const layout = [
      { i: "low", x: 0, y: 30, w: 30, h: 20 },
      { i: "high", x: 10, y: 0, w: 30, h: 40 },
      { i: "apart", x: 100, y: 0, w: 30, h: 20 },
    ];
    expect(resolveOverlaps(layout, 175)).toEqual([{ i: "low", x: 0, y: 40, w: 30, h: 20 }, layout[1], layout[2]]);
  });

  it("leaves the card just placed where it is and moves the ones under it", () => {
    const layout = [
      { i: "active", x: 0, y: 0, w: 107, h: 49 },
      { i: "templates", x: 22, y: 7, w: 65, h: 45 },
    ];
    expect(resolveOverlaps(layout, 175, "templates")).toEqual([{ i: "active", x: 0, y: 52, w: 107, h: 49 }, layout[1]]);
  });

  it("returns a layout without overlaps as it is", () => {
    const layout = [
      { i: "a", x: 0, y: 0, w: 35, h: 49 },
      { i: "b", x: 35, y: 0, w: 35, h: 49 },
      { i: "c", x: 0, y: 49, w: 70, h: 49 },
    ];
    expect(resolveOverlaps(layout, 175)).toBe(layout);
  });

  it("cycles modes", () => {
    expect(nextMode(["normal", "compact", "bars"], "compact")).toBe("bars");
    expect(nextMode(["normal", "compact", "bars"], "bars")).toBe("normal");
  });
});

describe("fitting a board to the screen", () => {
  it("makes the rows, gaps and padding add up to the room there is", () => {
    const fit = fitRows(905, 100, 4, 8);
    expect(fit.marginY).toBeLessThanOrEqual(8);
    expect(100 * fit.rowHeight + 99 * fit.marginY + 2 * 4).toBeCloseTo(905, 5);
  });

  it("gives up when the rows would be too thin to use", () => {
    expect(fitRows(300, 100, 4, 8)).toBeNull();
    expect(fitRows(0, 100, 4, 8)).toBeNull();
  });

  it("keeps every card inside the board's rows", () => {
    const layout = [
      { i: "a", x: 0, y: 4, w: 60, h: 86 },
      { i: "b", x: 60, y: 0, w: 60, h: 120 },
      { i: "c", x: 120, y: 0, w: 55, h: 40 },
    ];
    const kept = clampToRows(layout, 86);
    expect(kept[0]).toMatchObject({ y: 0, h: 86 });
    expect(kept[1]).toMatchObject({ y: 0, h: 86 });
    expect(kept[2]).toBe(layout[2]);
    expect(clampToRows([layout[2]], 86)).toEqual([layout[2]]);
  });

  it("leaves a minimized card's bar where it was put, low on the board", () => {
    const layout = [
      { i: "open", x: 0, y: 71, w: 60, h: 32 },
      { i: "bar", x: 60, y: 71, w: 60, h: 32 },
      { i: "last", x: 120, y: 83, w: 55, h: 32 },
    ];
    const kept = clampToRows(layout, 84, { bar: true, last: true }, 3);
    // The open card is pulled up to end on the last row; the bars only need their own rows.
    expect(kept[0]).toMatchObject({ y: 52, h: 32 });
    expect(kept[1]).toBe(layout[1]);
    expect(kept[2]).toMatchObject({ y: 81, h: 32 });
  });

  it("keeps the stored place of every card a gesture did not move", () => {
    const stored = [
      { i: "a", x: 0, y: 0, w: 60, h: 52 },
      { i: "low", x: 0, y: 71, w: 60, h: 32 },
    ];
    // "low" is shown pulled up; pressing a bar reports what is shown.
    const shown = [stored[0], { ...stored[1], y: 52 }];
    expect(keepUntouched(shown.map((item) => ({ ...item })), shown, stored)).toBe(stored);
    const moved = keepUntouched([{ ...stored[0], x: 10 }, { ...shown[1] }], shown, stored);
    expect(moved[0]).toMatchObject({ i: "a", x: 10 });
    expect(moved[1]).toBe(stored[1]);
  });

  it("re-packs a narrow board as cards that stay free, minimized ones keeping the height they open to", () => {
    const layout = [
      { i: "a", x: 0, y: 0, w: 35, h: 49, minW: 30, minH: 18 },
      { i: "b", x: 40, y: 0, w: 35, h: 60, minW: 30 },
      { i: "c", x: 0, y: 60, w: 70, h: 49, minW: 30 },
    ];
    const packed = repackFree(layout, { b: true }, 3, 175, 2, 49);
    expect(packed.map(({ i, x, y, w, h }) => [i, x, y, w, h])).toEqual([
      ["a", 0, 0, 87, 49],
      ["b", 87, 0, 87, 60],
      ["c", 0, 49, 87, 49],
    ]);
    expect(packed.every((item) => item.isDraggable && item.isResizable && item.minH === undefined)).toBe(true);
  });

  it("tiles scattered cards together without changing a size or leaving two overlapping", () => {
    const layout = [
      { i: "wide", x: 90, y: 300, w: 70, h: 49, minW: 30 },
      { i: "tall", x: 10, y: 120, w: 35, h: 74 },
      { i: "small", x: 130, y: 5, w: 35, h: 25 },
      { i: "small2", x: 60, y: 210, w: 35, h: 24 },
      { i: "bar", x: 20, y: 400, w: 35, h: 49 },
    ];
    const tiled = tileLayout(layout, 175, 80, (item) => (item.i === "bar" ? 3 : item.h));
    expect(tiled.map((item) => [item.i, item.w, item.h])).toEqual(layout.map((item) => [item.i, item.w, item.h]));
    expect(tiled[0].minW).toBe(30);
    const drawn = tiled.map((item) => ({ ...item, h: item.i === "bar" ? 3 : item.h }));
    for (const a of drawn) {
      expect(a.x).toBeGreaterThanOrEqual(0);
      expect(a.x + a.w).toBeLessThanOrEqual(175);
      for (const b of drawn) {
        if (a === b) continue;
        expect(a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h).toBe(false);
      }
    }
    // 210 columns of cards on a 175-column board: one row cannot hold them, two can.
    expect(Math.min(...drawn.map((item) => item.y))).toBe(0);
    expect(Math.max(...drawn.map((item) => item.y + item.h))).toBeLessThanOrEqual(80);
  });

  it("tiles a second row under the first when the cards are wider than the board", () => {
    const layout = ["a", "b", "c", "d", "e", "f"].map((i, n) => ({ i, x: n * 3, y: n * 40, w: 35, h: 49 }));
    const tiled = tileLayout(layout, 175);
    expect(tiled.filter((item) => item.y === 0)).toHaveLength(5);
    expect(tiled.filter((item) => item.y === 49)).toEqual([expect.objectContaining({ x: 0 })]);
  });
});
