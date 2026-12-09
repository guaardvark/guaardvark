// Calls the long take endpoints (backend/api/long_shot_api.py). Every call
// that changes a take answers with the whole take, so the page replaces its
// copy instead of patching it.
import axios from "axios";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";
const BASE = `${API_BASE}/long-shot`;

// File URLs arrive as /api/long-shot/<id>/file/...; put the API's host in front.
export const longTakeFileUrl = (url) => (url ? `${API_BASE.replace(/\/api\/?$/, "")}${url}` : null);

// { long_shots: [...], limits, lightning_installed, default_keyframe_model,
//   keyframe_models: [{id, label}], cast: [{id, name, kind, models: [id]}] }
export const listLongTakes = async () => (await axios.get(BASE)).data;

export const getLongTake = async (id) => (await axios.get(`${BASE}/${id}`)).data;

// Starts the plan stage; the take comes back with status "running".
export const createLongTake = async ({ brief, durationS, style, speedProfile, keyframeModel, subjectIds }) =>
  (await axios.post(BASE, {
    brief,
    duration_s: durationS,
    style: style || undefined,
    settings: { speed_profile: speedProfile, keyframe_model: keyframeModel || undefined, subject_ids: subjectIds || [] },
  })).data;

// patch: { camera?, look?, keyframes?: [{index, frame?, source?, image?}],
//          segments?: [{index, motion}],
//          settings?: {speed_profile?, keyframe_model?, subject_ids?} }
export const patchLongTakePlan = async (id, patch) => (await axios.patch(`${BASE}/${id}/plan`, patch)).data;

export const replanLongTake = async (id) => (await axios.post(`${BASE}/${id}/replan`, {})).data;

// order: the current keyframe indices in their new order.
export const reorderLongTakeKeyframes = async (id, order) =>
  (await axios.post(`${BASE}/${id}/keyframes/reorder`, { order })).data;

export const insertLongTakeKeyframe = async (id, { at, frame }) =>
  (await axios.post(`${BASE}/${id}/keyframes/insert`, { at, frame })).data;

// Removes the keyframe and deletes its picture file.
export const deleteLongTakeKeyframe = async (id, index) =>
  (await axios.delete(`${BASE}/${id}/keyframes/${index}`)).data;

// GPU stages. `only` limits the keyframes stage to those indices.
export const makeLongTakeKeyframes = async (id, only) =>
  (await axios.post(`${BASE}/${id}/keyframes`, only ? { only } : {})).data;

export const renderLongTake = async (id) => (await axios.post(`${BASE}/${id}/segments`, {})).data;
