import { describe, it, expect } from "vitest";
import {
  clipLabelKey, dropPlace, droppedRow, lengthText, makeCount, needsConfirm, parseSongTime, reachLines, rendersClips, rowDocuments, rowInserts,
  sizeText, songClipCount, sortDropped, takeNameFrom,
} from "./clips";
import { kindForFile } from "../videoeditor/useExternalDrop";

describe("clip-by-clip take helpers", () => {
  it("counts the clips Make clips would make", () => {
    expect(makeCount({ clips: { total: 5, ready: 2, to_make: 2, out_of_date: 1, failed: 0 } })).toBe(3);
    expect(makeCount({ clips: { total: 5, ready: 3, to_make: 0, out_of_date: 1, failed: 1 } })).toBe(2);
    expect(makeCount({})).toBe(0);
  });

  it("writes a take's length as minutes and seconds", () => {
    expect(lengthText({ duration_s: 125 })).toBe("2:05");
    expect(lengthText({ duration_s: 25 })).toBe("0:25");
    expect(lengthText({ duration_s: 1200 })).toBe("20:00");
  });

  it("names each clip state with a label a person reads", () => {
    expect(clipLabelKey("ready")).toBe("longTake.clips.state.ready");
    expect(clipLabelKey("out_of_date")).toBe("longTake.clips.state.needsRemaking");
    expect(clipLabelKey("not_made")).toBe("longTake.clips.state.notMade");
    expect(clipLabelKey("making")).toBe("longTake.clips.state.making");
    expect(clipLabelKey("failed")).toBe("longTake.clips.state.failed");
    expect(clipLabelKey("waiting_picture")).toBe("longTake.clips.state.pictureNotMade");
    expect(clipLabelKey("waiting_clip")).toBe("longTake.clips.state.clipBeforeNotMade");
    expect(clipLabelKey("something new")).toBe("longTake.clips.state.notMade");
  });

  it("asks before a change that would remake clips, and only then", () => {
    expect(needsConfirm({ clips_to_remake: [0, 1], pictures_to_remake: [] })).toBe(true);
    expect(needsConfirm({ clips_to_remake: [], pictures_to_remake: [2] })).toBe(true);
    expect(needsConfirm({ clips_to_remake: [], pictures_to_remake: [] })).toBe(false);
    expect(needsConfirm(null)).toBe(false);
  });

  it("writes disk use in megabytes or gigabytes", () => {
    expect(sizeText(52 * 1024 * 1024)).toBe("52 MB");
    expect(sizeText(1.5 * 1024 ** 3)).toBe("1.5 GB");
    expect(sizeText(0)).toBe("0 MB");
  });

  it("reads a song time typed as m:ss or as seconds", () => {
    expect(parseSongTime("1:05")).toBe(65);
    expect(parseSongTime(" 0:20.5 ")).toBe(20.5);
    expect(parseSongTime("45")).toBe(45);
    expect(parseSongTime("12.25")).toBe(12.25);
    expect(parseSongTime("")).toBeNull();
    expect(parseSongTime("1:75")).toBeNull();
    expect(parseSongTime("-3")).toBeNull();
    expect(parseSongTime("soon")).toBeNull();
  });

  it("counts the clips a new song take makes: a clip per stretch of the song or per picture, whichever is more", () => {
    expect(songClipCount(1, 60, 21)).toBe(3);
    expect(songClipCount(5, 60, 21)).toBe(5);
    expect(songClipCount(1, 42, 21)).toBe(2);
    expect(songClipCount(1, 5, 21)).toBe(1);
    expect(songClipCount(2, null, 21)).toBeNull();
    expect(songClipCount(2, 60, undefined)).toBeNull();
  });

  it("sorts dropped files into pictures, songs, videos and the rest", () => {
    const files = ["a.PNG", "b.jpg", "song.mp3", "take.wav", "intro.mp4", "notes.pdf", "noext"].map((name) => ({ name }));
    const sorted = sortDropped(files);
    expect(sorted.image.map((f) => f.name)).toEqual(["a.PNG", "b.jpg"]);
    expect(sorted.audio.map((f) => f.name)).toEqual(["song.mp3", "take.wav"]);
    expect(sorted.video.map((f) => f.name)).toEqual(["intro.mp4"]);
    expect(sorted.other.map((f) => f.name)).toEqual(["notes.pdf", "noext"]);
  });

  it("keeps dropped pictures and videos in the order they were dropped in", () => {
    const files = ["pier.mp4", "gull.png", "song.mp3", "tide.mov", "notes.pdf"].map((name) => new File(["x"], name));
    const sorted = { ...sortDropped(files), ordered: files };
    const row = droppedRow(sorted, [...sorted.image, ...sorted.video]);
    expect(row.map((f) => f.name)).toEqual(["pier.mp4", "gull.png", "tide.mov"]);
    // What the take cannot take now is left out; without the dropped order, pictures come before videos.
    expect(droppedRow(sorted, sorted.image).map((f) => f.name)).toEqual(["gull.png"]);
    expect(droppedRow({ image: sorted.image, video: sorted.video }, files).map((f) => f.name)).toEqual(["gull.png", "pier.mp4", "tide.mov"]);
  });

  it("matches dropped files with their stored documents, library items as they are", () => {
    const pier = new File(["x"], "pier.mp4");
    const gull = new File(["x"], "gull.png");
    const cut = { id: 7, kind: "video", filename: "harbor cut.mp4" };
    const uploaded = [{ id: 21, kind: "image" }, { id: 22, kind: "video" }, { id: 23, kind: "audio" }];
    expect(rowDocuments([pier, cut, gull], uploaded, kindForFile).map((d) => d.id)).toEqual([22, 7, 21]);
    // A file that was not stored is left out, and the rest keep their order.
    expect(rowDocuments([pier, gull], [{ id: 21, kind: "image" }], kindForFile).map((d) => d.id)).toEqual([21]);
  });

  it("lands several dropped files in order from the drop point, one row each", () => {
    const docs = [{ id: 4, kind: "video" }, { id: 5, kind: "image" }, { id: 6, kind: "video" }];
    expect(rowInserts(docs, 2)).toEqual([
      { at: 2, video: "4" },
      { at: 3, image: "5" },
      { at: 4, video: "6" },
    ]);
    expect(rowInserts([], 0)).toEqual([]);
  });

  it("names a take after the first file it was started with", () => {
    expect(takeNameFrom("Harbor walk.final.mp4")).toBe("Harbor walk.final");
    expect(takeNameFrom("pier at dusk.JPEG")).toBe("pier at dusk");
    expect(takeNameFrom("no ending")).toBe("no ending");
    expect(takeNameFrom(undefined)).toBe("");
  });

  it("places a drop before the card under its left half and after it under its right half", () => {
    const card = document.createElement("div");
    card.setAttribute("data-drop-at", "2");
    card.getBoundingClientRect = () => ({ left: 100, width: 80 });
    const picture = card.appendChild(document.createElement("img"));
    expect(dropPlace({ target: picture, clientX: 120 })).toBe(2);
    expect(dropPlace({ target: picture, clientX: 150 })).toBe(3);
    expect(dropPlace({ target: document.createElement("div"), clientX: 120 })).toBeNull();
  });
});

describe("what a change makes again and what it keeps", () => {
  const t = (key, values) => `${key.split(".").pop()} ${Object.values(values || {}).join("/")}`.trim();
  const row = (index, by, extra = {}) => ({ index, by, seed: 11, length_s: 3.5, ...extra });

  it("names each clip, how it is made, and the ones left alone", () => {
    expect(reachLines(t, { clips_to_remake: [1], clips_kept: [0, 2], next: [row(1, "render")] }))
      .toEqual(["nextRender 2/3.5/11", "keptClips 2/1, 3", "nothingYet"]);
  });

  it("does not say a clip is rendered when a stored one is used", () => {
    const back = { clips_to_remake: [1], clips_kept: [], next: [row(1, "version", { length_s: 5 })] };
    expect(reachLines(t, back)).toEqual(["nextVersion 2/5/11", "nothingRendered"]);
    expect(rendersClips(back)).toBe(false);
    expect(rendersClips({ clips_to_remake: [3], next: [row(3, "cut")] })).toBe(false);
    expect(rendersClips({ clips_to_remake: [1], next: [row(1, "render")] })).toBe(true);
  });

  it("gives the count when the answer does not say how, or names too many to read", () => {
    expect(reachLines(t, { clips_to_remake: [0, 1] })).toEqual(["confirmRemake 2"]);
    expect(rendersClips({ clips_to_remake: [0, 1] })).toBe(true);
    const many = Array.from({ length: 9 }, (_, i) => i);
    expect(reachLines(t, { clips_to_remake: many, next: many.map((i) => row(i, "render")) })).toEqual(["confirmRemake 9"]);
    expect(reachLines(t, { clips_to_remake: [], clips_kept: [0] })).toEqual([]);
  });
});
