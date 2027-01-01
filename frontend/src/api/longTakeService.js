// Calls the long take endpoints (backend/api/long_shot_api.py). Every call
// that changes a take answers with the whole take, so the page replaces its
// copy instead of patching it.
import axios from "axios";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";
const BASE = `${API_BASE}/long-shot`;

// File URLs arrive as /api/long-shot/<id>/file/...; put the API's host in front.
export const longTakeFileUrl = (url) => (url ? `${API_BASE.replace(/\/api\/?$/, "")}${url}` : null);

// { long_shots: [...], lightning_installed, default_keyframe_model,
//   limits: {min_s, max_s, segment_s, lengths: [{segments, duration_s, estimates: {<ratio>: {<size>: {<speed>: {seconds, measured, ...}}}}}]},
//   nest: {default_zoom, min_zoom, max_zoom, moves: [move]},
//   shift: {default_steps: {<move>: step}, min_step, max_step, moves: [move]},
//   canvases: {<ratio>: {<size>: [width, height]}} with the sizes (full, draft, quick) each shape is offered at,
//   joins: {<setting>: {min, max, off, whole}} for the settings that work on a take's joins,
//   keyframe_models: [{id, label}], cast: [{id, name, kind, models: [id]}] }
export const listLongTakes = async () => (await axios.get(BASE)).data;

export const getLongTake = async (id) => (await axios.get(`${BASE}/${id}`)).data;

// Starts the plan stage; the take comes back with status "running".
// startImage and endImage are library document ids: the pictures the take opens and ends on.
export const createLongTake = async ({ brief, title, durationS, style, speedProfile, keyframeModel, subjectIds, pictureEditor, startImage, endImage, aspectRatio, size, loras, shots }) =>
  (await axios.post(BASE, {
    brief,
    // The brief describes a whole video: it is planned as separate shots joined by cuts.
    ...(shots ? { shots: true } : {}),
    ...(title ? { title } : {}),
    duration_s: durationS,
    style: style || undefined,
    start_image: startImage || undefined,
    end_image: endImage || undefined,
    settings: {
      speed_profile: speedProfile,
      keyframe_model: keyframeModel || undefined,
      subject_ids: subjectIds || [],
      picture_editor: pictureEditor || undefined,
      aspect_ratio: aspectRatio || undefined,
      size: size || undefined,
      // {video_adapters?, video_text_encoder?, image_loras?}
      ...(loras || {}),
    },
  })).data;

// A take from a template file the backend has checked (projectTemplateService.checkProjectTemplate).
export const createLongTakeFromTemplate = async (template, title) =>
  (await axios.post(BASE, { template, ...(title ? { title } : {}) })).data;

// patch: { brief?, motion?, camera?, look?, keyframes?: [{index, frame?, source?, image?}],
//          segments?: [{index, motion?, sing?}] (sing: whether the clip lip-syncs the take's song),
//          settings?: {speed_profile?, keyframe_model?, subject_ids?, picture_editor?, nest_zoom?, nest_anchor?: [x, y], shift_step?, size?,
//                      video_adapters?: [{id, strength?}], video_text_encoder?, image_loras?: [{id, strength?}],
//                      pin_strength?, pin_strength_low?, pin_soften?, pin_grain?, detail_sigma? (null: back to the default)} }
export const patchLongTakePlan = async (id, patch) => (await axios.patch(`${BASE}/${id}/plan`, patch)).data;

// Deletes the take and its folder on disk.
export const deleteLongTake = async (id) => (await axios.delete(`${BASE}/${id}`)).data;

// Stops the running stage; the take comes back released.
export const stopLongTake = async (id) => (await axios.post(`${BASE}/${id}/stop`, {})).data;

export const replanLongTake = async (id) => (await axios.post(`${BASE}/${id}/replan`, {})).data;

// order: the current keyframe indices in their new order.
export const reorderLongTakeKeyframes = async (id, order) =>
  (await axios.post(`${BASE}/${id}/keyframes/reorder`, { order })).data;

// image: a library document id for the new picture; without one, `frame` describes a picture to draw.
// video: a library document id of a finished video brought in as the new row's clip (never rendered);
// thenLastFrame adds its last frame as the next picture, so the clip after it carries straight on.
export const insertLongTakeKeyframe = async (id, { at, frame, image, video, thenLastFrame, carry }) =>
  (await axios.post(`${BASE}/${id}/keyframes/insert`, {
    at, frame, ...(image ? { image } : {}), ...(video ? { video, then_last_frame: Boolean(thenLastFrame) } : {}),
    // carry: the new clip goes on from the last frame of the clip before it.
    ...(carry ? { carry: true } : {}),
  })).data;

// A take made clip by clip, straight from its pictures (library document ids, in order): nothing is planned.
// song: a library document id. Every clip sings its stretch of the song; there are as many clips as the
// pictures or the song's stretches, whichever is more, and clips past the last picture open on that picture.
// media, in place of pictures: the row in order, each { image: id } or { video: id }. A video comes in as a clip
// of its own; with a video first and no aspectRatio the take has the offered shape nearest that video's.
export const createLongTakeFromPictures = async ({ title, pictures, media, song, style, speedProfile, keyframeModel, subjectIds, pictureEditor, aspectRatio, size, loras }) =>
  (await axios.post(BASE, {
    ...(title ? { title } : {}),
    ...(media ? { media } : { pictures }),
    ...(song ? { song } : {}),
    style: style || undefined,
    settings: {
      speed_profile: speedProfile,
      // The model and cast for pictures drawn from a description later.
      keyframe_model: keyframeModel || undefined,
      subject_ids: subjectIds || [],
      picture_editor: pictureEditor || undefined,
      aspect_ratio: aspectRatio || undefined,
      size: size || undefined,
      // {video_adapters?, video_text_encoder?, image_loras?}
      ...(loras || {}),
    },
  })).data;

// Puts a song under the take, or replaces the one there: song is a library document id (left out, the take keeps
// its song and only the offset changes), offsetS the second of the song heard at the take's start, sing is "all"
// or "none" (optional). Refused while the take is running. Answers with the take.
export const setLongTakeSong = async (id, { song, offsetS, sing } = {}) =>
  (await axios.put(`${BASE}/${id}/song`, {
    ...(song != null ? { song } : {}),
    ...(offsetS != null ? { offset_s: offsetS } : {}),
    ...(sing != null ? { sing } : {}),
  })).data;

// Takes the song off the take; its singing clips become ordinary clips. Answers with the take.
export const removeLongTakeSong = async (id) => (await axios.delete(`${BASE}/${id}/song`)).data;

// Makes the clips that are not ready and keeps the rest. only: clip indices; redo: one clip made again as a new variation.
export const makeLongTakeClips = async (id, { only, redo } = {}) =>
  (await axios.post(`${BASE}/${id}/clips`, { ...(only ? { only } : {}), ...(redo != null ? { redo } : {}) })).data;

// Stitches the clips that are ready, in order up to the first that is not (CPU; runs beside a render).
export const finishLongTake = async (id) => (await axios.post(`${BASE}/${id}/finish`, {})).data;

export const pickLongTakeClip = async (id, index, version) =>
  (await axios.post(`${BASE}/${id}/clips/${index}/pick`, { version })).data;

export const deleteLongTakeClipVersion = async (id, index, version) =>
  (await axios.delete(`${BASE}/${id}/clips/${index}/versions/${version}`)).data;

// Paints a picture between picture `index` and the next (GPU); it comes back in plan.proposals to use or discard.
// direction: the way the camera travels there: "right", "left", "up" or "down".
export const paintLongTakeBetween = async (id, index, direction) =>
  (await axios.post(`${BASE}/${id}/between`, { index, direction })).data;

// Redraws picture `index` in the take's style (its look and picture LoRAs) with the image editor (GPU); the
// result comes back in plan.proposals with kind "restyle", to use in the picture's place or discard.
export const restyleLongTakePicture = async (id, index) =>
  (await axios.post(`${BASE}/${id}/keyframes/${index}/restyle`, {})).data;

export const settleLongTakeBetween = async (id, proposalId, accept) =>
  (await axios.post(`${BASE}/${id}/between/${proposalId}`, { accept })).data;

// A Video Editor project holding the take's ready clips: { project_id, name, clips }. It opens as the editor's current project.
export const openLongTakeInEditor = async (id) => (await axios.post(`${BASE}/${id}/editor`, {})).data;

// The take's ready clips as library files, in order: [{ id, filename }]. Asking again answers the same files.
// `clip`, a clip row's id, asks for that one alone.
export const longTakeLibraryClips = async (id, clip = null) =>
  (await axios.post(`${BASE}/${id}/library-clips`, clip ? { clip } : {})).data.clips;

// Which of these library files are clips of the take: [{ id, clip, current }]. `current` is false for an earlier version.
export const longTakeClipsAmong = async (id, ids) =>
  (await axios.get(`${BASE}/${id}/library-clips`, { params: { ids: ids.join(",") } })).data.clips;

// Whether the Video Editor answers on this install.
export const videoEditorAvailable = async () => {
  try {
    return (await axios.get(`${API_BASE}/video-editor/health`)).status === 200;
  } catch {
    return false;
  }
};

// Which ready clips a change to the row would send back, without making it: one of { order }, { delete: index }
// or { insert: { at } }. Answers { clips_to_remake: [index], pictures_to_remake: [] }.
export const previewLongTakeRow = async (id, { order, delete: index, insert }) => {
  if (order) return (await axios.post(`${BASE}/${id}/keyframes/reorder`, { order, dry_run: true })).data;
  if (index != null) return (await axios.delete(`${BASE}/${id}/keyframes/${index}`, { params: { dry_run: 1 } })).data;
  return (await axios.post(`${BASE}/${id}/keyframes/insert`, { ...insert, frame: insert.frame || "new", dry_run: true })).data;
};

// What a change would send back, without saving it: { clips_to_remake: [index], pictures_to_remake: [index] }.
export const previewLongTakePlan = async (id, patch) =>
  (await axios.patch(`${BASE}/${id}/plan`, { ...patch, dry_run: true })).data;

// Removes the keyframe and deletes its picture file.
export const deleteLongTakeKeyframe = async (id, index) =>
  (await axios.delete(`${BASE}/${id}/keyframes/${index}`)).data;

// GPU stages. `only` limits the keyframes stage to those indices.
export const makeLongTakeKeyframes = async (id, only) =>
  (await axios.post(`${BASE}/${id}/keyframes`, only ? { only } : {})).data;

export const renderLongTake = async (id) => (await axios.post(`${BASE}/${id}/segments`, {})).data;

export const changeLongTakeHistory = async (id, action, version) =>
  (await axios.post(`${BASE}/${id}/history`, { action, version })).data;

export const forkLongTake = async (id, body) =>
  (await axios.post(`${BASE}/${id}/fork`, body)).data;

// Queues a render of the take as it stands; the take stays editable and comes back with its queue.
export const queueLongTakeRender = async (id) => (await axios.post(`${BASE}/${id}/queue`)).data;

export const stopQueuedRender = async (id, queuedId) => (await axios.post(`${BASE}/${id}/queue/${queuedId}/stop`)).data;

export const removeQueuedRender = async (id, queuedId) => (await axios.delete(`${BASE}/${id}/queue/${queuedId}`)).data;

// The wand's note for one stretch, written from the person's text and every keyframe in order:
// { index, note, pictures_read, status }. Nothing is saved. `options` is { note?, instruction? }:
// note is the stretch's unsaved draft, which counts as the person's text. A plain string is read
// as the instruction, as older callers pass it.
export const suggestLongTakeNote = async (id, index, options) => {
  const { note, instruction } = typeof options === "string" ? { instruction: options } : options || {};
  const body = {
    ...(instruction ? { instruction } : {}),
    ...(typeof note === "string" && note.trim() ? { note } : {}),
  };
  return (await axios.post(`${BASE}/${id}/segments/${index}/wand`, body)).data;
};

// The wand for the whole take: writes every stretch's note in one pass from the person's text and
// the keyframes in order, and saves them as one step (one Undo). Answers with the take; may take a minute or more.
export const writeLongTakeNotes = async (id) => (await axios.post(`${BASE}/${id}/wand`, {})).data;
