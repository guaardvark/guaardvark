import { describe, expect, it } from "vitest";
import { directedFor, directedKey } from "./CutDirector";
import { cutFromProject, projectFromCut, projectMark, textsKey } from "./cutProject";

// A file as 3.12.2 wrote it: a song with a volume, a second sound and a picture in the bin, a text, notes and a plan.
const saved = {
  schemaVersion: 1, id: "a".repeat(32), name: "Harbor", scanMode: "motion", styleRecipeName: "Dark",
  timeline: {
    bin: [
      { clipId: "doc7", documentId: 7, filename: "a.mp4", kind: "video", keptRanges: null, durationSeconds: null },
      { clipId: "doc3", documentId: 3, filename: "s.wav", kind: "audio", isMasterSong: true, volume: 0.6 },
      { clipId: "doc4", documentId: 4, filename: "rain.wav", kind: "audio" },
      { clipId: "doc5", documentId: 5, filename: "still.png", kind: "image" },
    ],
    textElements: [{ id: 1, text: "Tonight", x: 320, y: 240, fontSize: 48, fontColor: "white", rotation: 0 }],
  },
  clipOverrides: { doc7: { energy: "high" } },
  plan: { result: { arrangement: { clips: [{ clip_id: "doc7", timeline_start: 0 }] }, clip_analyses: [{ clip_id: "doc7", subject: "boat" }], kept_ranges_by_clip: { doc7: [[0, 2]] }, song: { duration_seconds: 9 } } },
};

describe("a cut and its project file", () => {
  it("opens a project saved by 3.12.2 whole, its arrangement and its texts included", () => {
    const cut = cutFromProject(saved);
    expect(cut.clips).toEqual([{ id: 7, filename: "a.mp4" }]);
    expect(cut.song).toEqual({ id: 3, filename: "s.wav", volume: 0.6 });
    expect(cut.texts).toEqual([{ id: "1", text: "Tonight", x: 320, y: 240, fontSize: 48, fontColor: "white", rotation: 0 }]);
    const directed = directedFor(cut);
    expect(directed.result.arrangement.clips[0].clip_id).toBe("7");
    expect(directed.result.clip_analyses[0].clip_id).toBe("7");
    expect(directed.result.kept_ranges_by_clip).toEqual({ 7: [[0, 2]] });
  });

  it("writes back what it read, with the sounds and pictures a cut has no place for", () => {
    const back = projectFromCut(cutFromProject(saved));
    expect(back.timeline.bin.map((item) => item.clipId).sort()).toEqual(["doc3", "doc4", "doc5", "doc7"]);
    expect(back.timeline.bin.find((item) => item.clipId === "doc3")).toMatchObject({ isMasterSong: true, volume: 0.6 });
    expect(back.clipOverrides).toEqual({ doc7: { energy: "high" } });
    expect(back.plan.result.arrangement.clips[0].clip_id).toBe("doc7");
  });

  it("keeps what only this page has: trims, style, shape and the take", () => {
    const cut = { source: "clips", clips: [{ id: 7, filename: "a.mp4", trim: [1, null] }], song: null, texts: [], style: "walkthrough", frame: "tall", barsPerCut: 4, notes: {} };
    const file = JSON.parse(JSON.stringify(projectFromCut(cut, "ls_1")));
    expect(file.ui.takeId).toBe("ls_1");
    expect(cutFromProject(file)).toMatchObject({ clips: cut.clips, style: "walkthrough", frame: "tall", barsPerCut: 4 });
  });

  it("reads the song an older file keeps beside the bin", () => {
    const cut = cutFromProject({ timeline: { bin: [{ clipId: "doc7", documentId: 7, filename: "a.mp4" }], song: { documentId: 3, filename: "s.wav" } } });
    expect(cut.song).toEqual({ id: 3, filename: "s.wav" });
    expect(cut.clips).toHaveLength(1);
  });

  it("tells a changed cut from the saved one, and not a made video", () => {
    const cut = { ...cutFromProject(saved), style: "straight-cut", frame: "source", barsPerCut: 2 };
    const mark = projectMark(cut);
    expect(projectMark({ ...cut, made: { doc: { id: 1 } } })).toBe(mark);
    expect(projectMark({ ...cut, texts: [{ ...cut.texts[0], x: 500 }] })).not.toBe(mark);
    expect(projectMark({ ...cut, song: { ...cut.song, volume: 1 } })).not.toBe(mark);
  });

  it("knows a cut again after its keys come back in another order", () => {
    const turned = (value) => (Array.isArray(value) ? value.map(turned) : value && typeof value === "object"
      ? Object.fromEntries(Object.keys(value).reverse().map((key) => [key, turned(value[key])])) : value);
    const cut = cutFromProject(saved);
    expect(projectMark(turned(cut))).toBe(projectMark(cut));
    expect(textsKey(turned(cut.texts))).toBe(textsKey(cut.texts));
  });

  it("draws only texts with words", () => {
    expect(textsKey([{ id: "a", text: "  " }])).toBe("");
    expect(textsKey([{ id: "a", text: "Hi", x: 1 }])).toBe(textsKey([{ id: "b", text: "Hi", x: 1 }]));
    expect(directedKey({ clips: [], song: null })).toBeTruthy();
  });

  it("keeps a file that is on the timeline twice as two places, each with its trim and the arrangement's parts", () => {
    const clips = [{ uid: "c1", id: 7, filename: "a.mp4", trim: [0, 2] }, { uid: "c2", id: 9, filename: "b.mp4" }, { uid: "c3", id: 7, filename: "a.mp4", trim: [2, null] }];
    const saved = projectFromCut({ source: "clips", clips, song: null, texts: [], clipVolume: 0.5 });
    expect(saved.timeline.bin.map((item) => item.clipId)).toEqual(["doc7", "doc9", "doc7~c3"]);
    const opened = cutFromProject(saved);
    expect(opened.clips.map((clip) => [clip.id, clip.trim])).toEqual([[7, [0, 2]], [9, undefined], [7, [2, null]]]);
    expect(opened.clips[2].uid).toBe("c3");
    expect(opened.clipVolume).toBe(0.5);
  });
});
