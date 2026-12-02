// A start image Adjust & Retry loads back from a batch's saved image_paths
// (absolute server paths), in the {id, path, thumbnailUrl, name} shape the
// Prompt card shows.
//
// Image Gen writes to <uploads>/Images/ImageBatch_<id>/images/<file>, which
// /batch-image/image serves by batch id. Anything else under the uploads
// folder (a Files upload, a pick from the library) is served by
// /files/thumbnail?path=, relative to that folder.
export function restoredImage(path, index, apiBase) {
  const p = String(path || "").replace(/\\/g, "/");
  const parts = p.split("/");
  const name = parts[parts.length - 1] || `image_${index}.png`;
  const batchId = parts.slice(0, -1).reverse().find((part) => /^ImageBatch_/.test(part));
  if (batchId) {
    return {
      id: `${batchId}_${name}`,
      path,
      thumbnailUrl: `${apiBase}/batch-image/image/${batchId}/${encodeURIComponent(name)}?thumbnail=true`,
      name,
      batchId,
    };
  }
  const underUploads = p.match(/\/uploads\/(.+)$/);
  return {
    id: `path_${p}`,
    path,
    thumbnailUrl: underUploads
      ? `${apiBase}/files/thumbnail?path=${encodeURIComponent(underUploads[1])}`
      : null,
    name,
  };
}
