// frontend/src/api/imageTo3dService.js
// The 3D tab's backend (backend/api/image_to_3d_api.py). A run starts a tool
// job; its progress and result are read from /api/tools/jobs/<id>.

import { BASE_URL as API_BASE_URL, handleResponse } from "./apiClient";

export { getJob } from "./imageEditService";

const BASE_URL = `${API_BASE_URL}/image-to-3d`;

export const getCapabilities = async () =>
  handleResponse(await fetch(`${BASE_URL}/capabilities`, { method: "GET" }));

// { url, name, width, height }
export const uploadPhoto = async (file) => {
  const formData = new FormData();
  formData.append("file", file);
  return handleResponse(await fetch(`${BASE_URL}/uploads`, { method: "POST", body: formData }));
};

// { image } | { document_id } | { cast: { subject_id, sample_id } }, and seed
export const startRun = async (payload) =>
  handleResponse(
    await fetch(`${BASE_URL}/run`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  );

export const listModels = async (subjectId) => {
  const query = subjectId ? `?subject_id=${encodeURIComponent(subjectId)}` : "";
  return handleResponse(await fetch(`${BASE_URL}/models${query}`, { method: "GET" }));
};

// Gives a finished figure its moves; answers with a tool job like startRun. The
// job downloads the skeleton model first when it is missing (stage "installing").
export const startMoves = async (stem) =>
  handleResponse(
    await fetch(`${BASE_URL}/models/${encodeURIComponent(stem)}/moves`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ install: true }),
    }),
  );

export const deleteModel = async (stem) =>
  handleResponse(await fetch(`${BASE_URL}/models/${encodeURIComponent(stem)}`, { method: "DELETE" }));
