// Trigger words of a user LoRA (`trigger_words` on its catalog row) and how the
// Image Gen page puts them into its prompt. Only an explicit click calls
// withTriggerWords; nothing here runs on its own.

/** The row's trigger words, trimmed, blanks and repeats (any case) dropped. */
export function triggerWordsOf(row) {
  const raw = Array.isArray(row?.trigger_words) ? row.trigger_words : [];
  const seen = new Set();
  const words = [];
  for (const item of raw) {
    const word = String(item ?? '').trim();
    const key = word.toLowerCase();
    if (!word || seen.has(key)) continue;
    seen.add(key);
    words.push(word);
  }
  return words;
}

const escapeRegExp = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/** Whether the prompt already has the word, any case, not as part of a longer word. */
export function promptHasWord(prompt, word) {
  const w = String(word || '').trim();
  if (!w) return true;
  const re = new RegExp(`(^|[^\\p{L}\\p{N}_])${escapeRegExp(w)}(?=$|[^\\p{L}\\p{N}_])`, 'iu');
  return re.test(String(prompt || ''));
}

/** One prompt with the words it lacks put in front, comma-separated. */
function prependMissing(prompt, words) {
  const missing = words.filter((w) => !promptHasWord(prompt, w));
  if (missing.length === 0) return prompt;
  const body = String(prompt || '').trimStart();
  return body ? `${missing.join(', ')}, ${body}` : missing.join(', ');
}

/**
 * The prompt text with the trigger words added where they are missing: the
 * whole text in single mode, every non-blank line in bulk mode (one prompt per
 * line). An empty prompt becomes the words themselves.
 */
export function withTriggerWords(batchItems, words, inputMode) {
  const text = String(batchItems || '');
  const list = (words || []).filter((w) => String(w || '').trim());
  if (list.length === 0) return text;
  if (inputMode === 'bulk') {
    const lines = text.split('\n');
    if (!lines.some((line) => line.trim())) return list.join(', ');
    return lines.map((line) => (line.trim() ? prependMissing(line, list) : line)).join('\n');
  }
  return prependMissing(text, list);
}

/** Whether adding the words would change the prompt (some prompt lacks one). */
export function triggerWordsNeeded(batchItems, words, inputMode) {
  return withTriggerWords(batchItems, words, inputMode) !== String(batchItems || '');
}
