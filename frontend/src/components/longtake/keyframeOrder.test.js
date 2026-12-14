import { describe, it, expect } from "vitest";
import { orderAfterDrop, orderAfterMove, previewOrder } from "./keyframeOrder";

describe("orderAfterDrop", () => {
  it("moves a keyframe later and earlier", () => {
    expect(orderAfterDrop(4, 0, 3)).toEqual([1, 2, 0, 3]);
    expect(orderAfterDrop(4, 0, 4)).toEqual([1, 2, 3, 0]);
    expect(orderAfterDrop(4, 3, 0)).toEqual([3, 0, 1, 2]);
    expect(orderAfterDrop(4, 2, 1)).toEqual([0, 2, 1, 3]);
  });

  it("answers null for a drop on either side of the card itself", () => {
    expect(orderAfterDrop(4, 1, 1)).toBeNull();
    expect(orderAfterDrop(4, 1, 2)).toBeNull();
  });

  it("answers null outside the take", () => {
    expect(orderAfterDrop(4, -1, 2)).toBeNull();
    expect(orderAfterDrop(4, 4, 0)).toBeNull();
    expect(orderAfterDrop(4, 1, 5)).toBeNull();
    expect(orderAfterDrop(4, 1, -1)).toBeNull();
    expect(orderAfterDrop(4, 1, 1.5)).toBeNull();
  });
});

describe("orderAfterMove", () => {
  it("swaps a keyframe with its neighbour", () => {
    expect(orderAfterMove(4, 2, -1)).toEqual([0, 2, 1, 3]);
    expect(orderAfterMove(4, 1, 1)).toEqual([0, 2, 1, 3]);
  });

  it("cannot move the first earlier or the last later", () => {
    expect(orderAfterMove(4, 0, -1)).toBeNull();
    expect(orderAfterMove(4, 3, 1)).toBeNull();
    expect(orderAfterMove(1, 0, 1)).toBeNull();
  });
});

describe("previewOrder", () => {
  const keyframes = [0, 1, 2, 3].map((index) => ({ index, frame: `frame ${index}` }));
  const segments = [0, 1, 2].map((index) => ({ index, motion: `motion ${index}`, status: "done" }));

  it("puts the keyframes in the new order and keeps the notes of neighbours that stay", () => {
    const shown = previewOrder(keyframes, segments, [0, 1, 3, 2]);
    expect(shown.keyframes.map((k) => k.frame)).toEqual(["frame 0", "frame 1", "frame 3", "frame 2"]);
    expect(shown.segments).toEqual([
      { index: 0, motion: "motion 0", status: "done" },
      { index: 1, motion: "", status: "pending" },
      { index: 2, motion: "", status: "pending" },
    ]);
  });

  it("shows the take as it is for an order that does not fit it", () => {
    expect(previewOrder(keyframes, segments, [0, 1, 2]).keyframes).toBe(keyframes);
    expect(previewOrder(keyframes, segments, [0, 1, 2, 9]).keyframes).toBe(keyframes);
  });
});
