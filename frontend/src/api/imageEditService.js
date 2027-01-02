// frontend/src/api/imageEditService.js
// The Image Edit page's backend (backend/api/image_edit_api.py). A run waits in
// the page's queue; the queue and the earlier runs are read from /runs.

import { BASE_URL as API_BASE_URL, handleResponse } from "./apiClient";

const BASE_URL = `${API_BASE_URL}/image-edit`;

const postJson = async (path, body) => {
  const response = await fetch(`${BASE_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return handleResponse(response);
};

export const getCapabilities = async () => {
  const response = await fetch(`${BASE_URL}/capabilities`, { method: "GET" });
  return handleResponse(response);
};

// { url, name, width, height, full_width, full_height, consented, faces?, face_check_error? }.
// width and height are the copy the models edit, full_* the photo as it was sent.
export const uploadPhoto = async (file, { checkFaces = false } = {}) => {
  const formData = new FormData();
  formData.append("file", file);
  if (checkFaces) formData.append("check_faces", "true");
  const response = await fetch(`${BASE_URL}/uploads`, { method: "POST", body: formData });
  return handleResponse(response);
};

// The pose, depth or outline a render would follow in an uploaded picture -> { url, kind }
export const makePictureGuide = async (imageUrl, kind) => {
  const response = await fetch(`${API_BASE_URL}/batch-image/guide`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ image: imageUrl, kind }),
  });
  return handleResponse(response, { quiet: true });
};

// The strokes painted over a photo (a PNG, opaque where the edit may go) -> { url, coverage }
export const uploadMask = async (imageUrl, strokes) => {
  const formData = new FormData();
  formData.append("image", imageUrl);
  formData.append("file", strokes, "area.png");
  const response = await fetch(`${BASE_URL}/masks`, { method: "POST", body: formData });
  return handleResponse(response);
};

export const checkFaces = (imageUrl) => postJson("/faces", { image: imageUrl });

// The address of a small copy of a picture of the page, for a list of them.
export const thumbnailUrl = (imageUrl) => `${BASE_URL}/thumbnail?image=${encodeURIComponent(imageUrl)}`;

export const recordConsent = (imageUrl) => postJson("/consent", { image: imageUrl, confirmed: true });

// A picture already on the page as the page lists it; checkFaces adds the face check.
export const photoInfo = (imageUrl, checkFaces = false) => postJson("/faces", { image: imageUrl, check_faces: checkFaces });

// { mode, image, references, prompt, settings, adapters, mask, takes } -> { runs }: one queued run per take
export const startRun = (payload) => postJson("/run", payload);

// { image, settings: { x, y, width, height, shape } } in the full-size photo's pixels -> { runs }: the
// finished crop. It is cut while the page waits, with no model.
export const cropPhoto = (payload) => postJson("/crop", payload);

// { image, settings: { turn: "left" | "right" | "mirror" | "flip" } } -> { runs }: the turned picture, made while the page waits.
export const turnPhoto = (image, turn) => postJson("/turn", { image, settings: { turn } });

// Saves one of the page's pictures over the library file `documentId`, or beside it as a copy.
export const saveToLibrary = async ({ documentId, picture, saveMode, format, quality }) => {
  const response = await fetch(`${API_BASE_URL}/files/image/edit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ document_id: documentId, picture, save_mode: saveMode, quality, ...(format ? { format } : {}) }),
  });
  return handleResponse(response);
};

// { runs }: newest first, each with what was asked (request) and what came out (result)
export const listRuns = async () => {
  const response = await fetch(`${BASE_URL}/runs`, { method: "GET" });
  return handleResponse(response);
};

// Takes a waiting run out of line, or stops the one rendering.
export const cancelRun = (runId) => postJson(`/runs/${encodeURIComponent(runId)}/cancel`, {});

// Queues an earlier run again, exactly as it was asked.
export const retryRun = (runId) => postJson(`/runs/${encodeURIComponent(runId)}/retry`, {});

// Deletes a finished run and the picture it made.
export const deleteRun = async (runId) => {
  const response = await fetch(`${BASE_URL}/runs/${encodeURIComponent(runId)}`, { method: "DELETE" });
  return handleResponse(response);
};

// Forgets the failed and cancelled runs.
export const clearRuns = () => postJson("/runs/clear", {});

// Hands over the results an earlier version of the page listed in the browser.
export const importRuns = (entries) => postJson("/runs/import", { entries });

// A tool job's snapshot (GET /api/tools/jobs/<id>); waitS holds the answer
// until it finishes (at most 60 s). Used by pages that start tool jobs directly.
export const getJob = async (jobId, waitS = 0) => {
  const query = waitS > 0 ? `?wait_s=${waitS}` : "";
  const response = await fetch(`${API_BASE_URL}/tools/jobs/${encodeURIComponent(jobId)}${query}`, {
    method: "GET",
  });
  return handleResponse(response);
};
