// The backend sends times as ISO-8601 with an offset ("Z" or "±HH:MM"). A value
// without one (an older backend, or Python's str() of a naive datetime) is read
// as the convention the caller names: this machine's local time by default, or
// UTC for the columns stored that way.
const ZONE = /(?:[zZ]|[+-]\d\d:?\d\d)$/;

/** A server timestamp as a Date, or null when missing or unreadable. */
export function parseServerTime(value, naiveIs = "local") {
  if (!value) return null;
  let text = String(value).trim();
  if (text.length > 10 && text[10] === " ") text = `${text.slice(0, 10)}T${text.slice(11)}`;
  if (naiveIs === "utc" && text.includes("T") && !ZONE.test(text)) text = `${text}Z`;
  const date = new Date(text);
  return Number.isNaN(date.getTime()) ? null : date;
}
