// How long ago something happened, worded in the interface language:
// "5 minutes ago", "3 hours ago", "4 days ago". Empty for a missing or
// unreadable time.
import { uiLocale } from "../i18n";

const STEPS = [
  ["year", 365 * 24 * 3600],
  ["month", 30 * 24 * 3600],
  ["day", 24 * 3600],
  ["hour", 3600],
  ["minute", 60],
];

export function relativeAge(iso, now = Date.now()) {
  if (!iso) return "";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const seconds = Math.max(0, Math.round((now - then) / 1000));
  const format = new Intl.RelativeTimeFormat(uiLocale(), { numeric: "auto" });
  for (const [unit, size] of STEPS) {
    if (seconds >= size) return format.format(-Math.floor(seconds / size), unit);
  }
  return format.format(0, "minute");
}

/** The full local date and time, for a tooltip beside the age. */
export function fullDateTime(iso) {
  if (!iso) return "";
  const then = new Date(iso);
  return Number.isNaN(then.getTime()) ? "" : then.toLocaleString(uiLocale());
}
