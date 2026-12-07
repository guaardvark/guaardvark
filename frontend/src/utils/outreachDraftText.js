// What a person reads for an outreach draft row from /api/social-outreach.
//
// The API sends the words of a comment, post or reply as `text`. A Reddit
// share is stored differently: its draft_text is a JSON document
// {title, body, link_url}, which the poster reads back when it submits the
// link post, and `text` carries that document unchanged. These helpers read
// it so no view shows the JSON itself.

/** The parts of a share draft ({title, body, link, fields}), or null for any
 * other draft. `fields` is the stored document, kept so an edit writes back
 * every key it came with. */
export function shareParts(draft) {
  if ((draft?.action || "").toLowerCase() !== "share") return null;
  const raw = draft?.text ?? draft?.draft_text ?? "";
  if (typeof raw !== "string" || !raw.trimStart().startsWith("{")) return null;
  let fields;
  try {
    fields = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!fields || typeof fields !== "object" || Array.isArray(fields) || typeof fields.title !== "string") return null;
  return {
    title: fields.title.trim(),
    body: typeof fields.body === "string" ? fields.body.trim() : "",
    link: typeof fields.link_url === "string" ? fields.link_url.trim() : "",
    fields,
  };
}

/** A draft's words as plain text; a share reads as its title, then its body. */
export function draftWords(draft) {
  const share = shareParts(draft);
  if (share) return [share.title, share.body].filter(Boolean).join("\n\n");
  return draft?.text ?? draft?.draft_text ?? "";
}

/** The draft_text that stores an edited share, in the shape the poster reads. */
export function shareDraftText(share, { title, body }) {
  return JSON.stringify({ ...share.fields, title, body });
}

const bareLink = (url) => (url || "").replace(/^https?:\/\/(www\.)?/i, "").replace(/\/$/, "");

/**
 * A comment's text with one link put in place of another. The current link is
 * found however it was written (with or without the scheme, with a query);
 * the new one is written without the scheme, as the drafter writes links.
 * With no new link the current one is taken out; with no current one in the
 * text the new one is added on a line of its own.
 */
export function swapLink(text, currentUrl, nextUrl) {
  const words = text || "";
  const next = bareLink(nextUrl);
  const current = bareLink(currentUrl);
  if (current) {
    const escaped = current.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const written = new RegExp(`(https?:\\/\\/)?(www\\.)?${escaped}[^\\s)]*`, "i");
    if (written.test(words)) {
      const swapped = words.replace(written, next);
      return next ? swapped : swapped.replace(/[ \t]+$/gm, "").replace(/\n{3,}/g, "\n\n").trimEnd();
    }
  }
  if (next && words.toLowerCase().includes(next.toLowerCase())) return words;
  return next ? `${words.trimEnd()}\n\n${next}` : words;
}

/** The item of ``items`` ({url, ...}) whose link is written last in ``text``, or null. */
export function linkedItem(text, items) {
  const words = (text || "").toLowerCase();
  let found = null;
  let at = -1;
  for (const item of items || []) {
    const link = bareLink(item.url).toLowerCase();
    const where = link ? words.lastIndexOf(link) : -1;
    if (where > at) {
      at = where;
      found = item;
    }
  }
  return found;
}
