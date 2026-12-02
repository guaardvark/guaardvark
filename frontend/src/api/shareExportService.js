// frontend/src/api/shareExportService.js
// Vertical and square copies of a finished video for Shorts, TikTok and Reels
// (backend/api/media_recipe_api.py, /api/media/share/*). The copy is a file in
// the Library; nothing is posted anywhere.

const API_BASE = import.meta.env.VITE_API_BASE_URL || '/api';

const call = async (url, options) => {
  const res = await fetch(url, options);
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data.success === false) {
    throw new Error(data.error || data.message || `HTTP ${res.status}`);
  }
  return data;
};

/** A source as the routes name it: {documentId} or {batchId, video}. */
const sourceFields = (source) => (source?.documentId != null
  ? { document_id: source.documentId }
  : { batch_id: source?.batchId, video: source?.video });

/**
 * What the dialog shows before exporting.
 * @returns {Promise<{source: object, presets: object[], reframes: string[], defaults: object,
 *   short_form_max_seconds: number, end_card: {available: boolean, seconds: number}, caption: string}>}
 */
export async function getShareInfo(source) {
  const query = new URLSearchParams(
    Object.entries(sourceFields(source)).filter(([, v]) => v != null && v !== ''),
  );
  return call(`${API_BASE}/media/share/info?${query}`);
}

/**
 * Make the copy. Resolves when the file is in the Library.
 * @param {object} source {documentId} or {batchId, video}
 * @param {{preset: string, reframe: string, endCard: boolean}} options
 * @returns {Promise<{document_id: number, filename: string, url: string, result: object, caption: string}>}
 */
export async function exportForSharing(source, { preset, reframe, endCard }) {
  return call(`${API_BASE}/media/share/export`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...sourceFields(source), preset, reframe, end_card: Boolean(endCard) }),
  });
}

/** The absolute address of a URL the export routes return ("/api/..."). */
export const shareFileUrl = (url) => (url?.startsWith('/api/') ? `${API_BASE}${url.slice(4)}` : url);
