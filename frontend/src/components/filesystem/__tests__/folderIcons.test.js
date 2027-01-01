import { describe, expect, it } from "vitest";
import { iconsPerRow, packIcons, savedAfterDrop } from "../folderIcons";

const icon = (i, x, y) => ({ i, x, y, w: 4, h: 4 });
const spots = (layout) => layout.map((item) => [item.i, item.x, item.y, item.w]);

describe("folder icons", () => {
  it("keeps saved positions on a wide page and counts what fits on a narrow one", () => {
    expect(iconsPerRow(1500)).toBeNull();
    expect(iconsPerRow(350)).toBe(3);
    expect(iconsPerRow(60)).toBe(1);
  });

  it("packs a scattered layout in reading order", () => {
    const saved = [icon("c", 20, 9), icon("a", 0, 0), icon("b", 40, 0)];
    expect(spots(packIcons(saved, 2))).toEqual([["a", 0, 0, 1], ["b", 1, 0, 1], ["c", 0, 4, 1]]);
  });

  it("saves a dropped icon at its new place in the order", () => {
    const saved = [icon("a", 0, 0), icon("b", 4, 0), icon("c", 8, 0), icon("d", 12, 0)];
    expect(spots(savedAfterDrop(saved, { i: "a", x: 0, y: 4 }, 2)).map(([i]) => i)).toEqual(["b", "c", "a", "d"]);
    expect(spots(savedAfterDrop(saved, { i: "d", x: 0, y: 0 }, 2))[0]).toEqual(["d", 0, 0, 4]);
    expect(savedAfterDrop(saved, { i: "b", x: 1, y: 90 }, 2).at(-1).i).toBe("b");
  });
});
