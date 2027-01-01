// A cut and the named project it is saved as. The project file keeps the shape
// it has always had (backend/services/video_editor_projects.py), so one saved
// by an earlier version opens here, and one saved here opens in the phone app:
//   timeline.bin           clips, songs and pictures, {clipId, documentId, filename, kind, ...}
//   timeline.textElements  texts on the picture, in TEXT_SPACE
//   scanMode, styleRecipeName, clipOverrides (notes by clipId), plan ({result})
//   ui                     what only this page has: { trims, style, frame, barsPerCut, clipVolume, source, takeId }
// A file that is on the cut more than once is in the bin once for each place: doc5, doc5~c1abc.
import { directedFor, directedKey } from "./CutDirector";
import { clipKeys } from "./cutClips";

// The frame a text's numbers are written in, whatever the video's size: x is a part of 1920 across,
// y and fontSize a part of 1080 down (backend/services/video_text_overlay.py TEXT_SPACE).
export const TEXT_SPACE = { w: 1920, h: 1080 };

const clipIdOf = (id) => `doc${id}`;

// The same words for the same content: the page-state store hands objects back with their keys in another order.
const steady = (value) => JSON.stringify(value, (_key, held) => (held && typeof held === "object" && !Array.isArray(held)
  ? Object.fromEntries(Object.keys(held).sort().map((key) => [key, held[key]])) : held));

/** What decides how the texts come out on the video; "" when there is none to draw. */
export const textsKey = (texts) => {
  const drawn = (texts || []).filter((el) => (el.text || "").trim()).map(({ id: _id, ...el }) => el);
  return drawn.length ? steady(drawn) : "";
};

/** A plan's result with every clip id passed through `rename`. */
const renamed = (result, rename) => ({
  ...result,
  ...(result.arrangement ? { arrangement: { ...result.arrangement, clips: (result.arrangement.clips || []).map((clip) => ({ ...clip, clip_id: rename(clip.clip_id) })) } } : {}),
  ...(result.clip_analyses ? { clip_analyses: result.clip_analyses.map((row) => ({ ...row, clip_id: rename(row.clip_id) })) } : {}),
  ...(result.kept_ranges_by_clip ? { kept_ranges_by_clip: Object.fromEntries(Object.entries(result.kept_ranges_by_clip).map(([id, ranges]) => [rename(id), ranges])) } : {}),
});

/** The cut a project holds. */
export const cutFromProject = (project) => {
  const timeline = project?.timeline || {};
  const ui = project?.ui || {};
  // Files saved before a song was a clip of its own keep it beside the bin.
  const old = timeline.song?.documentId != null ? [{ ...timeline.song, clipId: clipIdOf(timeline.song.documentId), kind: "audio", isMasterSong: true }] : [];
  const bin = [...old, ...(timeline.bin || []).filter((item) => item?.documentId != null && item.documentId !== old[0]?.documentId)];
  const songs = bin.filter((item) => item.kind === "audio");
  const song = songs.find((item) => item.isMasterSong) || songs[0] || null;
  const videos = bin.filter((item) => (item.kind || "video") === "video");
  const clips = videos.map((item) => {
    const place = String(item.clipId).split("~")[1];
    return { ...(place ? { uid: place } : {}), id: item.documentId, filename: item.filename, ...(ui.trims?.[item.clipId] ? { trim: ui.trims[item.clipId] } : {}) };
  });
  const keys = clipKeys(clips);
  const idOf = { ...Object.fromEntries(bin.map((item) => [item.clipId, String(item.documentId)])), ...Object.fromEntries(videos.map((item, i) => [item.clipId, keys[i]])) };
  const cut = {
    source: ui.source === "take" ? "take" : "clips",
    clips,
    song: song ? { id: song.documentId, filename: song.filename, ...(Number.isFinite(song.volume) && song.volume !== 1 ? { volume: song.volume } : {}) } : null,
    texts: (Array.isArray(timeline.textElements) ? timeline.textElements : []).map((el, n) => ({ ...el, id: String(el.id ?? n + 1) })),
    recipe: project?.styleRecipeName || undefined,
    scanMode: project?.scanMode || undefined,
    notes: Object.fromEntries(
      Object.entries(project?.clipOverrides || {}).filter(([clipId]) => idOf[clipId]).map(([clipId, patch]) => [idOf[clipId], patch]),
    ),
    ...(ui.style ? { style: ui.style } : {}),
    ...(ui.frame ? { frame: ui.frame } : {}),
    ...(ui.barsPerCut ? { barsPerCut: ui.barsPerCut } : {}),
    ...(Number.isFinite(ui.clipVolume) ? { clipVolume: ui.clipVolume } : {}),
  };
  // Pictures and other sounds have no place on a cut; they are carried along so saving keeps them.
  const aside = bin.filter((item) => item !== song && !videos.includes(item));
  if (aside.length) cut.aside = aside;
  const result = project?.plan?.result;
  if (result?.arrangement && song && cut.clips.length) {
    cut.directed = {
      key: directedKey(cut), job: `project-${project.id || "saved"}`, notes: JSON.stringify(cut.notes),
      result: renamed(result, (id) => idOf[id] || String(id)),
    };
  }
  return cut;
};

/** What a cut is saved as. */
export const projectFromCut = (cut, takeId = null) => {
  const directed = directedFor(cut);
  const keys = clipKeys(cut.clips);
  const item = (doc, kind, key = doc.id) => ({ clipId: clipIdOf(key), documentId: doc.id, filename: doc.filename, kind, keptRanges: null, durationSeconds: null });
  return {
    timeline: {
      bin: [
        ...cut.clips.map((clip, i) => item(clip, "video", keys[i])),
        ...(cut.song ? [{ ...item(cut.song, "audio"), isMasterSong: true, volume: cut.song.volume ?? 1 }] : []),
        ...(cut.aside || []),
      ],
      textElements: cut.texts || [],
    },
    scanMode: cut.scanMode || "both-and",
    styleRecipeName: cut.recipe || "Default",
    clipOverrides: Object.fromEntries(Object.entries(cut.notes || {}).map(([id, patch]) => [clipIdOf(id), patch])),
    plan: directed ? { result: renamed(directed.result, clipIdOf) } : null,
    ui: {
      source: cut.source, style: cut.style, frame: cut.frame, barsPerCut: cut.barsPerCut, clipVolume: cut.clipVolume, takeId,
      trims: Object.fromEntries(cut.clips.map((clip, i) => [clipIdOf(keys[i]), clip.trim]).filter(([, trim]) => trim)),
    },
  };
};

/** A short mark of what a save would write, to tell a changed cut from a saved one. */
export const projectMark = (cut) => {
  const { plan, ...rest } = projectFromCut(cut);
  const text = steady([rest, plan ? cut.directed.job : null]);
  let hash = 5381;
  for (let i = 0; i < text.length; i += 1) hash = ((hash * 33) ^ text.charCodeAt(i)) >>> 0;
  return `${text.length}-${hash}`;
};

/** Whether there is anything on the cut to save. */
export const cutHasWork = (cut) => Boolean(cut.clips.length || cut.song || cut.texts?.length);
