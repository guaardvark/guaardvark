// frontend/src/api/embeddedRecipeService.js
// The settings a generated picture or clip carries inside it
// (backend/utils/embedded_recipe.py), read back so a dropped file can load
// them into the page that made it. The backend validates what the file
// holds; a file with no usable recipe reads as null.

const API_BASE = import.meta.env.VITE_API_BASE_URL || '/api';

// A clip's tags sit at the start of the file, so only that much is sent.
const VIDEO_HEAD_BYTES = 16 * 1024 * 1024;
// A picture's chunk sits at its end, so it goes whole, up to this size.
const IMAGE_MAX_BYTES = 60 * 1024 * 1024;

const IMAGE_FILE = /\.png$/i;
const VIDEO_FILE = /\.(mp4|mov|m4v)$/i;
const STASH_KEY = 'guaardvark_pendingRecipe';

/** True for the file types that can carry a recipe. */
export const canCarryRecipe = (file) =>
  Boolean(file?.name) && (IMAGE_FILE.test(file.name) || VIDEO_FILE.test(file.name));

/**
 * The recipe inside a dropped file, or null.
 * @param {File} file
 * @returns {Promise<object|null>} never rejects: an unreadable file has no recipe
 */
export async function readEmbeddedRecipe(file) {
  if (!canCarryRecipe(file)) return null;
  const isVideo = VIDEO_FILE.test(file.name);
  if (!isVideo && file.size > IMAGE_MAX_BYTES) return null;
  const part = isVideo && file.size > VIDEO_HEAD_BYTES ? file.slice(0, VIDEO_HEAD_BYTES) : file;
  const form = new FormData();
  form.append('file', part, file.name);
  try {
    const res = await fetch(`${API_BASE}/media/embedded-recipe`, { method: 'POST', body: form });
    if (!res.ok) return null;
    const data = await res.json();
    return data?.recipe && typeof data.recipe === 'object' ? data.recipe : null;
  } catch {
    return null;
  }
}

/** The recipe inside a Library file, or null. */
export async function readDocumentRecipe(documentId) {
  try {
    const res = await fetch(`${API_BASE}/media/embedded-recipe/document/${documentId}`);
    if (!res.ok) return null;
    const data = await res.json();
    return data?.recipe && typeof data.recipe === 'object' ? data.recipe : null;
  } catch {
    return null;
  }
}

/** The first file among `files` that carries a recipe: {file, recipe} or null. */
export async function firstRecipeAmong(files) {
  for (const file of (files || []).filter(canCarryRecipe).slice(0, 4)) {
    const recipe = await readEmbeddedRecipe(file);
    if (recipe) return { file, recipe };
  }
  return null;
}

/** The page that loads a recipe of this kind. */
export const recipePage = (recipe) => (recipe?.kind === 'video' ? '/video' : '/batch-images');

/** Keep a recipe for the page about to open (same tab only). */
export function stashRecipe(recipe) {
  try {
    sessionStorage.setItem(STASH_KEY, JSON.stringify(recipe));
  } catch {
    /* storage unavailable: the page opens without it */
  }
}

/** Take the kept recipe if it is of `kind`; it is removed either way once read. */
export function takeStashedRecipe(kind) {
  try {
    const raw = sessionStorage.getItem(STASH_KEY);
    if (!raw) return null;
    const recipe = JSON.parse(raw);
    if (recipe?.kind !== kind) return null;
    sessionStorage.removeItem(STASH_KEY);
    return recipe;
  } catch {
    return null;
  }
}
