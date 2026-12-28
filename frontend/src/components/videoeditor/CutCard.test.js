import { describe, expect, it } from "vitest";
import { cutKey, cutSource } from "./CutCard";
import { cutStateKey } from "./useEditorTools";
import { trimFrom, trimTo } from "./ClipTrim";

const cut = { source: "clips", clips: [{ id: 7, filename: "a.mp4" }, { id: 9, filename: "b.mp4" }], song: null, style: "walkthrough", frame: "source", barsPerCut: 2 };

describe("the cut that is asked for", () => {
  it("is the listed clips in order, with a song only when one was chosen", () => {
    expect(cutSource(cut, null)).toEqual({ kind: "library", ids: [7, 9] });
    expect(cutSource({ ...cut, song: { id: 3, filename: "s.mp3" } }, null)).toEqual({ kind: "library", ids: [7, 9], song_id: 3 });
  });

  it("is the open take when the joined take was chosen", () => {
    expect(cutSource({ ...cut, source: "take" }, { id: "ls_0123456789ab" })).toEqual({ kind: "long_take", id: "ls_0123456789ab" });
    expect(cutSource({ ...cut, source: "take" }, null).kind).toBe("library");
  });

  it("makes an earlier plan stale when the order, the song or the style changes", () => {
    const key = cutKey(cut, null);
    expect(cutKey({ ...cut, clips: [...cut.clips].reverse() }, null)).not.toBe(key);
    expect(cutKey({ ...cut, song: { id: 3 } }, null)).not.toBe(key);
    expect(cutKey({ ...cut, style: "hybrid-proof" }, null)).not.toBe(key);
    // Bars between cuts only count once there is a song to count bars in.
    expect(cutKey({ ...cut, barsPerCut: 4 }, null)).toBe(key);
  });

  it("sends a trim for every clip once one is trimmed, and a trim makes the plan stale", () => {
    const trimmed = { ...cut, clips: [cut.clips[0], { ...cut.clips[1], trim: [0.5, null] }] };
    expect(cutSource(trimmed, null)).toEqual({ kind: "library", ids: [7, 9], ranges: [null, [0.5, null]] });
    expect(cutKey(trimmed, null)).not.toBe(cutKey(cut, null));
  });

  it("keeps a start and an end that leave something to play", () => {
    expect(trimFrom(null, 1.2)).toEqual([1.2, null]);
    expect(trimFrom([0, 3], 1.2)).toEqual([1.2, 3]);
    expect(trimFrom([0, 3], 3.5)).toEqual([3.5, null]);   // a start after the end drops the end
    expect(trimTo(null, 2)).toEqual([0, 2]);
    expect(trimTo([1, null], 2)).toEqual([1, 2]);
    expect(trimTo([1, null], 1)).toBeNull();              // nothing would be left
  });

  it("is kept under a name the page-state store accepts", () => {
    expect(cutStateKey("ls_B2473b0cdd01")).toBe("board/cut-ls-b2473b0cdd01");
    expect(cutStateKey(null)).toBe("board/cut-new");
  });
});
