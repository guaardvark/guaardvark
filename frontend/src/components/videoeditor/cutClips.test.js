import { describe, expect, it } from "vitest";
import { clipKeys, fillsFrame, frameOf, insertAt, moveTo, placesOf, splitAt, totalOf, trimEdge, withUids } from "./cutClips";

const facts = {
  1: { seconds: 6, width: 1920, height: 1080, fps: 30 }, 2: { seconds: 3, width: 1280, height: 720, fps: 24 }, 3: { seconds: 4, width: 720, height: 1280, fps: 60 },
};
const clips = [{ uid: "a", id: 1, filename: "a.mp4" }, { uid: "b", id: 2, filename: "b.mp4", trim: [1, null] }, { uid: "c", id: 3, filename: "c.mp4" }];
const order = (list) => list.map((clip) => clip.uid);

describe("clips on the timeline", () => {
  it("lie one after the other, each as long as the part it shows", () => {
    expect(placesOf(clips, facts).map(({ start, length }) => [start, length])).toEqual([[0, 6], [6, 2], [8, 4]]);
    expect(totalOf(placesOf(clips, facts))).toBe(12);
    expect(totalOf([])).toBe(0);
  });

  it("go in where they are dropped, the same file as often as it is dropped", () => {
    const more = insertAt(clips, [{ id: 1, filename: "a.mp4" }, { id: 2, filename: "b.mp4" }], 1);
    expect(more.map((clip) => clip.id)).toEqual([1, 1, 2, 2, 3]);
    expect(new Set(order(more)).size).toBe(5);
    expect(insertAt(clips, [{ id: 9, filename: "z" }], 0)[0].id).toBe(9);
    expect(insertAt(clips, [{ id: 9, filename: "z" }])[3].id).toBe(9);
  });

  it("move into a gap, and stay where they are for the gaps beside them", () => {
    expect(order(moveTo(clips, "a", 3))).toEqual(["b", "c", "a"]);
    expect(order(moveTo(clips, "c", 0))).toEqual(["c", "a", "b"]);
    expect(moveTo(clips, "b", 1)).toBeNull();
    expect(moveTo(clips, "b", 2)).toBeNull();
  });

  it("are trimmed from either edge, never past the file or to nothing", () => {
    expect(trimEdge(clips[0], facts, "start", 2)).toEqual([2, null]);
    expect(trimEdge(clips[0], facts, "end", -1.5)).toEqual([0, 4.5]);
    expect(trimEdge(clips[1], facts, "start", -9)).toBeUndefined();
    expect(trimEdge(clips[1], facts, "end", 9)).toEqual([1, null]);
    expect(trimEdge(clips[1], facts, "start", 9)).toEqual([2.9, null]);
  });

  it("are split at a moment into two parts that play as the one did", () => {
    const two = splitAt(clips, facts, 7.5);
    expect(two.map((clip) => clip.trim)).toEqual([undefined, [1, 2.5], [2.5, null], undefined]);
    expect(totalOf(placesOf(two, facts))).toBe(12);
    expect(splitAt(clips, facts, 6.02)).toBeNull();
    expect(splitAt(clips, facts, 40)).toBeNull();
  });

  it("keep a name of their own when a file is there twice", () => {
    expect(clipKeys([{ uid: "a", id: 1 }, { uid: "b", id: 1 }, { uid: "c", id: 2 }])).toEqual(["1", "1~b", "2"]);
    expect(order(withUids([{ id: 7 }, { id: 7 }]))).toEqual(["c0-7", "c1-7"]);
  });

  it("make a video of the largest clip's size at the highest rate", () => {
    expect(frameOf(clips, facts)).toEqual({ width: 1920, height: 1080, fps: 60 });
    expect(frameOf(clips, {})).toBeNull();
    expect(fillsFrame(facts[2], 16 / 9)).toBe(true);
    expect(fillsFrame(facts[3], 16 / 9)).toBe(false);
  });
});
