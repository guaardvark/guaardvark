// What the Infographic form's text amounts to, read the way the backend reads
// it (api/infographic_api.py, InfographicSpec.compose_prompt), so the page can
// say what will be lettered before anything is queued.

/** Label lines as the backend takes them: one per line, blanks dropped. */
export const labelLines = (callouts) =>
  String(callouts || '').split('\n').map((line) => line.trim()).filter(Boolean);

/** Hashtags as the backend takes them: split on spaces and commas. */
export const hashtagList = (hashtags) =>
  String(hashtags || '').replace(/,/g, ' ').split(/\s+/).filter(Boolean);

// "…", “…” and '…'. An apostrophe inside a word (DOESN'T) opens nothing.
const QUOTED = /"[^"\n]+"|“[^”\n]+”|(?<![A-Za-z])'[^'\n]+'(?![A-Za-z])/g;

/** How many quoted texts a freeform prompt holds: the words a model letters. */
export const quotedTextCount = (rawPrompt) => (String(rawPrompt || '').match(QUOTED) || []).length;

/** The text elements a structured form will letter. */
export const letteredElements = ({ title, callouts, footer, hashtags }) => ({
  title: Boolean(String(title || '').trim()),
  labels: labelLines(callouts).length,
  footer: Boolean(String(footer || '').trim()),
  hashtags: hashtagList(hashtags).length,
});

/**
 * Whether `labels` is more than the chosen model keeps apart, and an installed
 * model without that limit to offer instead. Limits come from the model list
 * (`crowded_at`, measured on the backend); null when there is nothing to say.
 */
export const crowdedLabels = (models, modelId, labels) => {
  const chosen = (models || []).find((m) => m.id === modelId);
  if (!chosen?.crowded_at || labels < chosen.crowded_at) return null;
  const alternative = (models || []).find(
    (m) => m.installed && m.id !== modelId && !m.license_note && (!m.crowded_at || labels < m.crowded_at),
  );
  return { limit: chosen.crowded_at, model: chosen, alternative: alternative || null };
};

/** Why Generate is off, as a translation key; null when it can run. */
export const blockedReason = ({ mode, scene, rawPrompt, model, hasInstalled }) => {
  if (!hasInstalled) return 'images.infographic.blocked.noModel';
  if (!model) return 'images.infographic.blocked.pickModel';
  if (mode === 'freeform') return String(rawPrompt || '').trim() ? null : 'images.infographic.blocked.noPrompt';
  return String(scene || '').trim() ? null : 'images.infographic.blocked.noScene';
};
