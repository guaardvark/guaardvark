// Keyframe order for a long take. A keyframe's index is its position in the
// take (backend/services/long_shot.py, edit_keyframes), and a reorder sends
// the current indices in their new order. Each helper answers null when the
// move changes nothing or falls outside the take, so nothing is sent.

const identity = (count) => Array.from({ length: count }, (_, i) => i);

const changed = (order) => order.some((value, position) => value !== position);

const inRange = (count, value) => Number.isInteger(value) && value >= 0 && value < count;

// The order after the keyframe at `from` is dropped in `slot`: 0 is before the
// first keyframe and `count` after the last.
export function orderAfterDrop(count, from, slot) {
  if (!inRange(count, from) || !Number.isInteger(slot) || slot < 0 || slot > count) return null;
  const order = identity(count).filter((i) => i !== from);
  order.splice(slot > from ? slot - 1 : slot, 0, from);
  return changed(order) ? order : null;
}

// The order after the keyframe at `from` moves `step` places (-1 earlier, 1 later).
export function orderAfterMove(count, from, step) {
  const to = from + step;
  if (!inRange(count, from) || !inRange(count, to)) return null;
  return orderAfterDrop(count, from, to > from ? to + 1 : to);
}

// What the strip shows while a reorder is on its way: the keyframes in their
// new order, and between them the stretches. A stretch whose two keyframes are
// still neighbours keeps its note; every other one is shown without a note,
// as the backend sends it back to pending.
export function previewOrder(keyframes, segments, order) {
  if (!Array.isArray(order) || order.length !== keyframes.length) return { keyframes, segments };
  const byIndex = new Map(keyframes.map((k) => [k.index, k]));
  const rows = order.map((index) => byIndex.get(index));
  if (rows.some((row) => !row)) return { keyframes, segments };
  const bySegment = new Map((segments || []).map((s) => [s.index, s]));
  const stretches = order.slice(0, -1).map((index, position) => {
    const kept = order[position + 1] === index + 1 ? bySegment.get(index) : null;
    return kept ? { ...kept, index: position } : { index: position, motion: "", status: "pending" };
  });
  return { keyframes: rows, segments: stretches };
}
