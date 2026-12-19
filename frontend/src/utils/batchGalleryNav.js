// The enlarged view in Image generation steps past the open job into the jobs
// listed under Recent batches, in the order they are listed there.

// A listed job the enlarged view can open: finished, with at least one image
// (the same jobs a click on a Recent batches row opens as a gallery).
const viewable = (batch) =>
  batch?.status === 'completed' && (batch.completed_images ?? 0) > 0;

// The nearest viewable job before (dir -1) or after (dir 1) the open one, or
// null when the open job is not listed or nothing viewable lies that way.
export function neighbourBatch(history, openBatchId, dir) {
  if (!Array.isArray(history) || !openBatchId) return null;
  const at = history.findIndex((b) => b?.batch_id === openBatchId);
  if (at < 0) return null;
  for (let i = at + dir; i >= 0 && i < history.length; i += dir) {
    if (viewable(history[i])) return history[i];
  }
  return null;
}
