// frontend/src/api/varkvidService.js
// VarkVid's backend (backend/api/varkvid_api.py). Plans and renders start tool
// jobs, read from /api/tools/jobs/<id>.

import { BASE_URL as API_BASE_URL, handleResponse } from "./apiClient";

const BASE_URL = `${API_BASE_URL}/varkvid`;

const postJson = async (path, body) => {
  const response = await fetch(`${BASE_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  return handleResponse(response);
};

const getJson = async (path) => handleResponse(await fetch(`${BASE_URL}${path}`, { method: "GET" }));

export const getStatus = () => getJson("/status");
export const listRuns = () => getJson("/runs");
export const getProgress = (key) => getJson(`/progress/${encodeURIComponent(key)}`);
export const stopRender = (key) => postJson(`/progress/${encodeURIComponent(key)}/stop`);

// { brief, seconds, shapes, look, facts, notes, previous } -> the job's first snapshot
export const startPlan = (payload) => postJson("/plan", payload);
export const reviewPlan = (plan, shapes) => postJson("/review", { plan, shapes });
export const startRender = (payload) => postJson("/render", payload);
// One run, a plan kept for review included (its `shapes` is empty until it renders).
export const getRun = (runId) => getJson(`/runs/${encodeURIComponent(runId)}`);
// Render a kept plan; { voice, track, shapes } replace what it was asked with.
export const renderRun = (runId, payload) => postJson(`/runs/${encodeURIComponent(runId)}/render`, payload);
// Every planned shot of a run on one numbered picture (kind "plan"), or frames of its video ("video").
export const sheetUrl = (runId, kind = "plan") =>
  `${BASE_URL}/runs/${encodeURIComponent(runId)}/sheet?kind=${encodeURIComponent(kind)}`;
export const openInShotcut = (runId, shape) =>
  postJson(`/runs/${encodeURIComponent(runId)}/open/${encodeURIComponent(shape)}`);

// A still of the shot as it will look: { url } (an object URL), or { code } saying
// why it cannot be drawn ("TOO_LONG" when the text does not fit the layout).
// A small still of a title shot in one style, for the style menu.
export const styleSampleUrl = (look) => `${BASE_URL}/styles/${encodeURIComponent(look)}/sample`;

export const previewShot = async (payload, signal) => {
  const response = await fetch(`${BASE_URL}/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    return { code: body?.error?.code || "NO_PREVIEW" };
  }
  return { url: URL.createObjectURL(await response.blob()) };
};

// A line read as the render would read it, as an object URL. One shot:
// { voice, cast, narration }. A voice on its own: { voice, narrations, names, speaker, sample }.
export const hearVoice = async (payload, signal) => {
  const response = await fetch(`${BASE_URL}/hear`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
  if (!response.ok) await handleResponse(response);
  return URL.createObjectURL(await response.blob());
};

export const addTrack = async (file) => {
  const formData = new FormData();
  formData.append("file", file);
  return handleResponse(await fetch(`${BASE_URL}/tracks`, { method: "POST", body: formData }));
};

export const addMedia = async (file) => {
  const formData = new FormData();
  formData.append("file", file);
  return handleResponse(await fetch(`${BASE_URL}/media`, { method: "POST", body: formData }));
};

// A video package (.zip) -> { plan, shapes, voice, track, problems }, or { brief } when it only holds a prompt.
export const openPackage = async (file) => {
  const formData = new FormData();
  formData.append("file", file);
  return handleResponse(await fetch(`${BASE_URL}/packages`, { method: "POST", body: formData }));
};

// A finished run as a package, for a download link.
export const runPackageUrl = (runId) => `${BASE_URL}/runs/${encodeURIComponent(runId)}/package`;

// The plan on the card as a package: { blob, name }.
export const savePackage = async (payload) => {
  const response = await fetch(`${BASE_URL}/package`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) await handleResponse(response);
  const named = /filename="?([^";]+)"?/.exec(response.headers.get("Content-Disposition") || "");
  return { blob: await response.blob(), name: named?.[1] || "video.video.zip" };
};

// The job's snapshot; waitS holds the answer until it finishes (at most 60 s).
export const getJob = async (jobId, waitS = 0) => {
  const query = waitS > 0 ? `?wait_s=${waitS}` : "";
  const response = await fetch(`${API_BASE_URL}/tools/jobs/${encodeURIComponent(jobId)}${query}`, {
    method: "GET",
  });
  return handleResponse(response);
};
