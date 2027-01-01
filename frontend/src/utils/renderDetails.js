/**
 * The short line a finished picture's lightbox shows under its prompt (#691):
 * model, size, steps, guidance, seed and render time, each only when the
 * result has it (older pictures have fewer).
 *
 * `metadata` is the batch result's metadata, `generationTime` its
 * `generation_time` in seconds; `modelName(id)` gives the model's display
 * name, `t` the page's translate function.
 */
export function renderDetailsParts(metadata, generationTime, { modelName, t }) {
  const m = metadata || {};
  const parts = [];
  const has = (v) => v !== undefined && v !== null && v !== "";
  if (has(m.model_used)) parts.push(modelName ? modelName(m.model_used) : String(m.model_used));
  if (has(m.dimensions)) parts.push(String(m.dimensions).replace(/\s*x\s*/i, "×"));
  if (has(m.steps) && Number(m.steps) > 0) parts.push(t("imagesBatch.lightbox.details.steps", { count: Number(m.steps) }));
  if (has(m.guidance)) parts.push(t("imagesBatch.lightbox.details.guidance", { value: m.guidance }));
  if (has(m.seed_used)) parts.push(t("imagesBatch.lightbox.details.seed", { seed: m.seed_used }));
  const seconds = Number(generationTime);
  if (Number.isFinite(seconds) && seconds > 0) {
    const value = seconds < 10 ? Math.round(seconds * 10) / 10 : Math.round(seconds);
    parts.push(t("imagesBatch.lightbox.details.time", { value }));
  }
  return parts;
}
