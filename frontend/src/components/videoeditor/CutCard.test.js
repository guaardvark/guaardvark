import { describe, expect, it } from "vitest";
import { cutKey, cutSource, madeFor, withSong } from "./CutCard";
import { cutStateKey } from "./useEditorTools";
import { trimFrom, trimTo } from "./ClipTrim";
import { directedFor, directedKey, planRequest } from "./CutDirector";
import { cutEdits } from "./useEditorTools";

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

  it("lets a first song lie under the clips, and keeps how one that is replaced was used", () => {
    expect({ ...cut, ...withSong(cut, { id: 3, filename: "s.mp3" }) }).toMatchObject({ song: { id: 3, filename: "s.mp3" }, barsPerCut: 0 });
    const on = { ...cut, song: { id: 3, filename: "s.mp3", volume: 0.4 } };
    expect({ ...on, ...withSong(on, { id: 4, filename: "t.mp3" }) }).toMatchObject({ song: { id: 4, volume: 0.4 }, barsPerCut: 2 });
  });

  it("makes the video stale when a volume changes, and leaves one made before there were volumes alone", () => {
    const under = { ...cut, barsPerCut: 0, song: { id: 3, filename: "s.mp3" } };
    expect(cutKey({ ...under, clipVolume: 0.5 }, null)).not.toBe(cutKey(under, null));
    expect(cutKey({ ...under, song: { ...under.song, volume: 0.5 } }, null)).not.toBe(cutKey(under, null));
    const made = { key: JSON.stringify([{ kind: "library", ids: [7, 9] }, "walkthrough", "source", null]), doc: { id: 1 } };
    expect(madeFor({ ...cut, made }, null)).toBe(made);
    expect(madeFor({ ...cut, made, clipVolume: 0 }, null)).toBeNull();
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

describe("the Art Director's arrangement on a cut", () => {
  const cut = {
    source: "clips",
    clips: [{ id: 5, filename: "a.mp4" }, { id: 7, filename: "b.mp4", trim: [1, 3] }],
    song: { id: 9, filename: "song.wav" },
    notes: { 7: { energy: "high" } },
  };

  it("asks for the listed clips by their library names, with trims and notes", () => {
    expect(planRequest(cut, 4)).toEqual({
      bin_clips: [{ clip_id: "5", document_id: 5, name: "a.mp4" }, { clip_id: "7", document_id: 7, name: "b.mp4" }],
      song_document_id: 9,
      scan_mode: "both-and",
      style_recipe_name: "Default",
      seed: 4,
      clip_overrides: { 7: { energy: "high" } },
      clip_limits: { 7: [1, 3] },
    });
  });

  it("belongs to the cut only while the clips, trims, song, recipe and scan are the same", () => {
    const directed = { key: directedKey(cut), job: "j1", result: { arrangement: { clips: [] } } };
    expect(directedFor({ ...cut, directed })).toBe(directed);
    expect(directedFor({ ...cut, directed, notes: {} })).toBe(directed);
    expect(directedFor({ ...cut, directed, clips: [...cut.clips].reverse() })).toBeNull();
    expect(directedFor({ ...cut, directed, clips: [cut.clips[0], { id: 7, filename: "b.mp4" }] })).toBeNull();
    expect(directedFor({ ...cut, directed, song: { id: 10 } })).toBeNull();
    expect(directedFor({ ...cut, directed, recipe: "Grunge" })).toBeNull();
    expect(directedFor({ ...cut, directed, scanMode: "motion" })).toBeNull();
    expect(directedFor({ ...cut, directed, source: "take" })).toBeNull();
  });

  it("counts the video made from a cut as no edit, so undo never steps over it", () => {
    expect(cutEdits({ ...cut, made: { key: "k" }, making: { job: "j" }, project: { id: "p" } })).toBe(cutEdits(cut));
    expect(cutEdits({ ...cut, song: null })).not.toBe(cutEdits(cut));
  });
});

describe("a project saved on the earlier editor page", () => {
  it("comes onto the cut with its clips, song, recipe, scan and notes", async () => {
    const { cutFromProject } = await import("./cutProject");
    const project = {
      styleRecipeName: "Dark",
      scanMode: "motion",
      clipOverrides: { doc7: { energy: "high" }, gone: { mood: "tense" } },
      timeline: {
        bin: [
          { clipId: "doc7", documentId: 7, filename: "a.mp4", kind: "video" },
          { clipId: "doc9", documentId: 9, filename: "b.mp4" },
          { clipId: "doc3", documentId: 3, filename: "s.wav", kind: "audio", isMasterSong: true },
        ],
      },
    };
    expect(cutFromProject(project)).toEqual({
      source: "clips",
      clips: [{ id: 7, filename: "a.mp4" }, { id: 9, filename: "b.mp4" }],
      song: { id: 3, filename: "s.wav" },
      recipe: "Dark",
      scanMode: "motion",
      notes: { 7: { energy: "high" } },
      texts: [],
    });
    expect(cutFromProject({ timeline: { bin: [] } }).clips).toEqual([]);
  });
});
