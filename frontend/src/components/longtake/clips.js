// Small helpers for a long take made clip by clip: one stored clip per picture.
import { kindForFile } from "../videoeditor/useExternalDrop";

// Files dropped from the computer, by what the take can do with them; `other` is everything else.
export const sortDropped = (files) => {
  const sorted = { image: [], audio: [], video: [], other: [] };
  for (const file of files || []) sorted[kindForFile(file?.name, "other")].push(file);
  return sorted;
};

// The pictures and videos among what was dropped, in the order they were dropped in. `sorted` is what
// sortDropped gave (or the same shape for library items), `kept` the ones the take can take now.
export const droppedRow = (sorted, kept) => {
  const wanted = new Set(kept);
  return (sorted.ordered || [...sorted.image, ...sorted.video]).filter((entry) => wanted.has(entry));
};

// The stored documents for a dropped row, in its order: an entry already in the library is itself, a
// file from the computer is the next uploaded document of its kind.
export const rowDocuments = (row, uploaded, kindOf) => {
  const waiting = { image: uploaded.filter((d) => d.kind === "image"), video: uploaded.filter((d) => d.kind === "video") };
  return row.map((entry) => (entry instanceof File ? waiting[kindOf(entry.name)]?.shift() : entry)).filter(Boolean);
};

// One insert for each dropped document, from place `at` on. A video is one row: it cuts straight to
// whatever follows it, and a generated clip after it is added only when the person asks for one.
export const rowInserts = (docs, at) => docs.map((doc, n) => (
  doc.kind === "video" ? { at: at + n, video: String(doc.id) } : { at: at + n, image: String(doc.id) }
));

// A take's name from the first file it was started with: the file's name without its ending.
export const takeNameFrom = (filename) => String(filename || "").replace(/\.[A-Za-z0-9]{1,5}$/, "").trim().slice(0, 120);

// The place in the row a file dropped at this point lands at. Cards and timeline clips carry their
// place in data-drop-at: the left half of one is before it, the right half after it. null away from them.
export const dropPlace = (event) => {
  const card = event?.target?.closest?.("[data-drop-at]");
  const at = card ? Number(card.getAttribute("data-drop-at")) : NaN;
  if (!Number.isInteger(at)) return null;
  const rect = card.getBoundingClientRect();
  return event.clientX < rect.left + rect.width / 2 ? at : at + 1;
};

const STATE_LABELS = {
  ready: "ready",
  making: "making",
  not_made: "notMade",
  out_of_date: "needsRemaking",
  failed: "failed",
  waiting_picture: "pictureNotMade",
  waiting_clip: "clipBeforeNotMade",
};

// A time in a song as m:ss.
export const songTime = (seconds) => {
  const total = Math.round(Number(seconds) || 0);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
};

// A time typed for a song, as m:ss, m:ss.s or plain seconds; null when it is not one.
export const parseSongTime = (text) => {
  const s = String(text ?? "").trim();
  let m = /^(\d+):([0-5]?\d(?:\.\d+)?)$/.exec(s);
  if (m) return Number(m[1]) * 60 + Number(m[2]);
  m = /^\d+(?:\.\d+)?$/.exec(s);
  return m ? Number(s) : null;
};

// How many clips a new take from `pictures` pictures and a song of `songS` seconds makes: one per stretch of
// the song (at most `clipS` seconds each, as the backend splits it) or one per picture, whichever is more.
// null when the song's length or the stretch length is not known.
export const songClipCount = (pictures, songS, clipS) => {
  const song = Number(songS);
  const step = Number(clipS);
  if (!(song > 0) || !(step > 0)) return null;
  return Math.max(Number(pictures) || 0, Math.max(1, Math.ceil(song / step - 1e-9)));
};

// The label for a clip's state as the backend names it (long_shot.clip_state).
export const clipLabelKey = (state) => `longTake.clips.state.${STATE_LABELS[state] || "notMade"}`;

// How many clips "Make clips" would make now: those not made, out of date or failed.
export const makeCount = (take) => {
  const c = take?.clips;
  return c ? (c.to_make || 0) + (c.out_of_date || 0) + (c.failed || 0) : 0;
};

// A take's length as m:ss.
export const lengthText = (take) => {
  const total = Math.round(Number(take?.duration_s) || 0);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
};

// Whether a dry run says the change would send finished clips or pictures back.
export const needsConfirm = (preview) =>
  Boolean(preview && ((preview.clips_to_remake || []).length || (preview.pictures_to_remake || []).length));

export const sizeText = (bytes) => {
  const mb = (Number(bytes) || 0) / (1024 * 1024);
  return mb >= 1024 ? `${Math.round((mb / 1024) * 10) / 10} GB` : `${Math.round(mb)} MB`;
};

// Whether a clip can be made now by itself: one that is not ready, is not being made, and is not a video the person brought in.
export const canMakeClip = (seg) => Boolean(seg) && !seg.own && ["not_made", "out_of_date", "failed", "waiting_picture", "waiting_clip"].includes(seg.state);

// A length in seconds as a person reads it: 3.5, 5.
export const secondsText = (seconds) => String(Math.round((Number(seconds) || 0) * 100) / 100);

// What making a clip would do, in one sentence, from the backend's `next` ({ seed, length_s, by });
// `made` is whether the row holds a clip already. "" when there is nothing to say.
export const nextText = (t, number, next, made) => {
  if (!next) return "";
  const values = { number, seconds: secondsText(next.length_s), seed: next.seed };
  if (next.by === "version") return t("longTake.clips.nextVersion", values);
  if (next.by === "cut") return t("longTake.clips.nextCut", values);
  return t(made ? "longTake.clips.nextRender" : "longTake.clips.nextRenderFirst", values);
};

// The most clips a question about a change spells out one by one; past it the count says it.
const SPELLED_OUT = 6;

// The lines that say what a change (a dry run's answer) makes again and what it keeps. The count alone
// where the answer does not say how each clip is made, or names too many to read.
export const reachLines = (t, preview) => {
  const again = preview?.clips_to_remake || [];
  if (!again.length) return [];
  const next = preview.next || [];
  const spelled = next.length === again.length && next.length <= SPELLED_OUT;
  const lines = spelled
    ? next.map((row) => nextText(t, row.index + 1, row, true))
    : [t("longTake.clips.confirmRemake", { count: again.length })];
  const kept = preview.clips_kept || [];
  if (kept.length) lines.push(t("longTake.clips.keptClips", { count: kept.length, clips: kept.map((i) => i + 1).join(", ") }));
  if (spelled) lines.push(t(next.some((row) => row.by === "render") ? "longTake.clips.nothingYet" : "longTake.clips.nothingRendered"));
  return lines;
};

// Whether a change renders anything: a clip taken from one already stored is not rendered.
export const rendersClips = (preview) => {
  const again = preview?.clips_to_remake || [];
  const next = preview?.next || [];
  return again.length > 0 && !(next.length === again.length && next.every((row) => row.by !== "render"));
};
