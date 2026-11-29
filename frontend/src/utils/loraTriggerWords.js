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

/**
 * The trigger words Add will keep for a LoRA from a Look-up `preview`: the
 * card's, plus the header words of the file picked (`files[i].trigger_words`).
 * The Look-up's own `trigger_words` also hold the words of the file in a pasted
 * file link, so those come off when a different file is picked. Words the Look-up
 * did not read (files it skipped) are not guessed.
 */
export function lookupTriggerWords(preview, pickedSrc) {
  if (!preview) return [];
  const files = Array.isArray(preview.files) ? preview.files : [];
  const fileWords = (src) => (src ? triggerWordsOf(files.find((f) => f?.src === src)) : []);
  const linked =
    preview.src && pickedSrc !== preview.src
      ? new Set(fileWords(preview.src).map((w) => w.toLowerCase()))
      : new Set();
  const card = triggerWordsOf(preview).filter((w) => !linked.has(w.toLowerCase()));
  return triggerWordsOf({ trigger_words: [...card, ...fileWords(pickedSrc)] });
}

const escapeRegExp = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

const WORD_CHAR = /[\p{L}\p{N}_]/u;
const collapse = (s) => String(s || '').replace(/\s+/g, ' ');

/**
 * Whether the prompt already has the word, any case and any spacing, not as
 * part of a longer word. The word-boundary test applies at an edge of the word
 * only where that edge is a letter or digit, so "<s0>" is found in "a<s0>".
 */
export function promptHasWord(prompt, word) {
  const w = collapse(word).trim();
  if (!w) return true;
  const chars = Array.from(w);
  const before = WORD_CHAR.test(chars[0]) ? '(?<![\\p{L}\\p{N}_])' : '';
  const after = WORD_CHAR.test(chars[chars.length - 1]) ? '(?![\\p{L}\\p{N}_])' : '';
  return new RegExp(`${before}${escapeRegExp(w)}${after}`, 'iu').test(collapse(prompt));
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
 * line). An empty prompt becomes the words themselves. A word already in
 * `lookAndFeel`, which goes on the end of every prompt, is not added.
 */
export function withTriggerWords(batchItems, words, inputMode, lookAndFeel = '') {
  const text = String(batchItems || '');
  const list = (words || []).filter((w) => String(w || '').trim() && !promptHasWord(lookAndFeel, w));
  if (list.length === 0) return text;
  if (inputMode === 'bulk') {
    const lines = text.split('\n');
    if (!lines.some((line) => line.trim())) return list.join(', ');
    return lines.map((line) => (line.trim() ? prependMissing(line, list) : line)).join('\n');
  }
  return prependMissing(text, list);
}

/** Whether adding the words would change the prompt (some prompt lacks one). */
export function triggerWordsNeeded(batchItems, words, inputMode, lookAndFeel = '') {
  return withTriggerWords(batchItems, words, inputMode, lookAndFeel) !== String(batchItems || '');
}
