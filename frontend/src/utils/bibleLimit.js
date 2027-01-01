// How much of a member's identity bible a picture drawn with its LoRA reads.
// The backend shortens it when it writes the prompt (cast_lock.bible_for_lock);
// this counts the same way, so the page can say where that happens while the
// text is typed. The stored text is never shortened.

/**
 * @param {string} bible
 * @param {string} name   the member's name, which the prompt leaves out in front
 * @param {number} [limit]
 * @returns {{count: number, over: boolean, lastWords: string}} lastWords: the
 *   end of the part that is read, empty when all of it is
 */
export function bibleReach(bible, name, limit) {
  const plain = (text) => (text || '').split(/\s+/).filter(Boolean).join(' ');
  let text = plain(bible);
  const label = plain(name);
  if (label && text.toLowerCase().startsWith(label.toLowerCase())) {
    text = text.slice(label.length).replace(/^[ :,-]+/, '') || text;
  }
  const count = [...text].length;
  if (!limit || count <= limit) return { count, over: false, lastWords: '' };
  // To the end of a phrase, or of a word when no phrase ends before the limit.
  const cut = [...text].slice(0, limit + 1).join('');
  const phraseEnd = [...cut.matchAll(/[,.;](?=\s)/g)].pop()?.index;
  const read = cut.slice(0, phraseEnd ?? Math.max(cut.lastIndexOf(' '), 0));
  return { count, over: true, lastWords: read.split(' ').slice(-4).join(' ').replace(/[.,;:]+$/, '') };
}
