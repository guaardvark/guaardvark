// frontend/src/api/imageBatchService.js
// Deleting one image or infographic batch (DELETE /api/batch-image/delete/<id>).

import { BASE_URL } from "./apiClient";
import { translate } from "../i18n";

/**
 * Remove a batch from disk with its Library rows. Resolves to what went:
 * { batch_id, display_name, images, files, bytes, deleted }. Rejects with an
 * Error whose `status` is the HTTP status: 409 while the batch is queued or
 * rendering, 404 when it is no longer on disk.
 */
export async function deleteImageBatch(batchId) {
  let response;
  try {
    response = await fetch(`${BASE_URL}/batch-image/delete/${encodeURIComponent(batchId)}`, {
      method: "DELETE",
    });
  } catch (err) {
    throw Object.assign(new Error(translate("images.batchCard.deleteFailed", { reason: err?.message || String(err) })), { status: 0 });
  }
  let body = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (response.ok && body?.success !== false) {
    return body?.data || {};
  }
  const reason = body?.error?.message || body?.message || `HTTP ${response.status}`;
  const message =
    response.status === 409
      ? translate("images.batchCard.deleteBusy")
      : response.status === 404
        ? translate("images.batchCard.deleteMissing")
        : translate("images.batchCard.deleteFailed", { reason });
  throw Object.assign(new Error(message), { status: response.status });
}
