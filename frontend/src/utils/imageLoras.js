// Which of the person's image LoRAs a page offers. The Image Gen page and the
// "Image LoRAs for keyframes" panel both read the adapter rows of
// GET /batch-image/models through these.

/** Installed LoRAs that Commercial-safe models does not refuse. */
export function usableImageLoras(adapters) {
  return (adapters || []).filter((a) => a.is_downloaded && !a.commercial_blocked);
}

/**
 * The LoRAs made for a render on any of `families` (a row names its families
 * in `applies_to`). One family for a picked model; several for stills that
 * render on more than one.
 * @param {Array<object>} rows       usable adapter rows
 * @param {Array<string>|string} families
 */
export function imageLorasFor(rows, families) {
  const wanted = (Array.isArray(families) ? families : [families]).filter(Boolean);
  return (rows || []).filter((a) => (a.applies_to || []).some((f) => wanted.includes(f)));
}
