// A stacked LoRA list as the video and image LoRA panels keep it: [{id, strength?}],
// each LoRA at most once.

/** The list with each LoRA once; the first pick of a LoRA (and its strength) stays. */
export function uniquePicks(picks) {
  const seen = new Set();
  return (picks || []).filter((pick) => {
    if (!pick?.id || seen.has(pick.id)) return false;
    seen.add(pick.id);
    return true;
  });
}

/** Turns a LoRA on (added once, at the end) or off (every pick of it removed). */
export function togglePick(picks, id, on) {
  const list = uniquePicks(picks);
  if (!on) return list.filter((pick) => pick.id !== id);
  return list.some((pick) => pick.id === id) ? list : [...list, { id }];
}

/**
 * What a typed strength means: "" is the LoRA's own strength (null), a number
 * above `max` is held at `max`, and zero, a negative or a non-number is not a
 * strength (invalid, so the field goes back to what it had).
 * @returns {{valid: boolean, value: number|null}}
 */
export function readStrength(draft, max) {
  const text = String(draft ?? "").trim();
  if (text === "") return { valid: true, value: null };
  const number = Number(text);
  if (!Number.isFinite(number) || number <= 0) return { valid: false, value: null };
  return { valid: true, value: Math.min(number, max) };
}
