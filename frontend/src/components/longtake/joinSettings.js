// The settings that work on a long take's joins, the points where it passes
// through a pinned keyframe (JOIN_SETTINGS in backend/services/long_shot.py).
// The backend gives each one's range: { min, max, off, whole }, where "off" is
// the value a new take starts with and an emptied field returns to.
export const JOIN_KEYS = [
  "pin_strength",
  "pin_strength_low",
  "pin_soften",
  "pin_grain",
  "detail_sigma",
];

// The text a field shows for a stored value; an unset value shows empty.
export const joinDraft = (value) => (value == null ? "" : String(value));

// The value a typed text stands for: null for an empty field (back to off),
// undefined for text that is not a number inside the range.
export const joinValue = (text, range) => {
  const trimmed = String(text ?? "").trim();
  if (trimmed === "") return null;
  const number = Number(trimmed);
  if (!Number.isFinite(number) || number < range.min || number > range.max) return undefined;
  if (range.whole && !Number.isInteger(number)) return undefined;
  return number;
};

// How many of the take's join settings are away from off.
export const joinsChanged = (settings, ranges) =>
  JOIN_KEYS.filter((key) => ranges?.[key] && (settings?.[key] ?? ranges[key].off) !== ranges[key].off).length;
