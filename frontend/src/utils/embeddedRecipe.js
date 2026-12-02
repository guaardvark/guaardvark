// frontend/src/utils/embeddedRecipe.js
// Turns a recipe read from a file (api/embeddedRecipeService.js) into the
// values each generator page's form holds. The pages keep presets rather than
// raw numbers, so a size or a length is matched to the nearest choice the
// current model offers.

/** The key of `presets` ({key: {ratio}}) closest in shape to width x height. */
export function nearestAspect(width, height, presets) {
  if (!width || !height) return null;
  const target = Math.log(width / height);
  let best = null;
  Object.entries(presets || {}).forEach(([key, preset]) => {
    if (!preset?.ratio) return;
    const distance = Math.abs(Math.log(preset.ratio) - target);
    if (!best || distance < best.distance) best = { key, distance };
  });
  return best ? best.key : null;
}

/** The key of `presets` ({key: {baseSize}}) whose long side is closest. */
export function nearestSize(width, height, presets) {
  if (!width || !height) return null;
  const long = Math.max(width, height);
  let best = null;
  Object.entries(presets || {}).forEach(([key, preset]) => {
    if (!preset?.baseSize) return;
    const distance = Math.abs(preset.baseSize - long);
    if (!best || distance < best.distance) best = { key, distance };
  });
  return best ? best.key : null;
}

/** The key of `presets` ({key: {duration_frames}}) closest to `frames`. */
export function nearestDuration(frames, presets) {
  if (!frames) return null;
  let best = null;
  Object.entries(presets || {}).forEach(([key, preset]) => {
    if (!preset?.duration_frames) return;
    const distance = Math.abs(preset.duration_frames - frames);
    if (!best || distance < best.distance) best = { key, distance };
  });
  return best ? best.key : null;
}

/** The id of the row in `rows` ([{id, path}]) a recipe's model names, by id or by repository path. */
export function matchModelId(model, rows) {
  if (!model) return null;
  const row = (rows || []).find((m) => m.id === model) || (rows || []).find((m) => m.path && m.path === model);
  return row ? row.id : null;
}

/** LoRA names in a recipe that `available` ([{id}]) lists, and those it does not. */
export function splitLoras(recipe, available) {
  const ids = new Set((available || []).map((a) => a.id));
  const found = [];
  const missing = [];
  (recipe?.loras || []).forEach((lora) => {
    (ids.has(lora.name) ? found : missing).push(lora);
  });
  return { found, missing };
}

/** A short label for messages: the start of the prompt, else the model. */
export function recipeLabel(recipe, limit = 48) {
  const text = String(recipe?.prompt || recipe?.model || '').replace(/\s+/g, ' ').trim();
  return text.length > limit ? `${text.slice(0, limit).trimEnd()}…` : text;
}
