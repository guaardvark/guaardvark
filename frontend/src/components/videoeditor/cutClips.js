// The clips of a cut as the timeline arranges them: one after the other, no gaps.
//   { uid, id, filename, trim? }   uid: this place on the timeline; id: the library file, which may be
//   on it more than once (a split, or the same video dropped twice); trim: [from, to] in seconds into
//   the file, `to` null for its end.
// Every function answers a new list; lengths come from `facts`, { [id]: { seconds, width, height, ... } }.

// The shortest piece a trim or a split leaves, in seconds.
export const SHORTEST_S = 0.1;
// Shown while a clip's real length is not known yet.
const GUESS_S = 5;

let counter = 0;
export const newUid = () => `c${Date.now().toString(36)}${(counter += 1).toString(36)}`;

/** The list with a uid on every clip; one saved before clips had them gets the same ones each time. */
export const withUids = (clips) => (clips || []).map((clip, i) => (clip.uid ? clip : { ...clip, uid: `c${i}-${clip.id}` }));

/** What to call each clip where a file is named once: the file's id, and with its place for a further piece of it. */
export const clipKeys = (clips) => {
  const seen = new Set();
  return (clips || []).map((clip, i) => {
    const plain = String(clip.id);
    const key = seen.has(plain) ? `${plain}~${clip.uid || i}` : plain;
    seen.add(plain);
    return key;
  });
};

const secondsOf = (clip, facts) => Number(facts?.[clip.id]?.seconds) || null;

/** The part of its file a clip shows: [from, to]. `to` is null while the file's length is not known. */
export const partOf = (clip, facts) => {
  const whole = secondsOf(clip, facts);
  const to = clip.trim?.[1] ?? whole;
  return [clip.trim?.[0] ?? 0, whole && to ? Math.min(to, whole) : to];
};

/** Where each clip lies: [{ start, length, from, known }], in seconds. */
export const placesOf = (clips, facts) => {
  let at = 0;
  return (clips || []).map((clip) => {
    const [from, to] = partOf(clip, facts);
    const length = to == null ? GUESS_S : Math.max(SHORTEST_S, to - from);
    const place = { start: at, length, from, known: to != null };
    at += length;
    return place;
  });
};

export const totalOf = (places) => (places.length ? places[places.length - 1].start + places[places.length - 1].length : 0);

/** Library files put in at place `at`, in their order. */
export const insertAt = (clips, docs, at) => {
  const place = Math.max(0, Math.min(clips.length, at ?? clips.length));
  return [...clips.slice(0, place), ...docs.map((doc) => ({ uid: newUid(), id: doc.id, filename: doc.filename })), ...clips.slice(place)];
};

/** The clip moved into the gap `slot` (0 before the first, the count after the last); null when that changes nothing. */
export const moveTo = (clips, uid, slot) => {
  const from = clips.findIndex((clip) => clip.uid === uid);
  if (from < 0 || slot == null || slot === from || slot === from + 1) return null;
  const rest = clips.filter((clip) => clip.uid !== uid);
  const to = slot > from ? slot - 1 : slot;
  return [...rest.slice(0, to), clips[from], ...rest.slice(to)];
};

/** A trim that keeps the whole file is no trim. */
const tidy = (trim, whole) => {
  const from = Math.max(0, Math.round(trim[0] * 1000) / 1000);
  const to = trim[1] == null || (whole && trim[1] >= whole - 0.001) ? null : Math.round(trim[1] * 1000) / 1000;
  return from <= 0 && to === null ? undefined : [from, to];
};

/** The trim after one edge ("start" or "end") is moved by `by` seconds, held inside the file. */
export const trimEdge = (clip, facts, edge, by) => {
  const whole = secondsOf(clip, facts);
  const [from, to] = partOf(clip, facts);
  if (to == null) return clip.trim;
  return edge === "start"
    ? tidy([Math.min(to - SHORTEST_S, Math.max(0, from + by)), to], whole)
    : tidy([from, Math.max(from + SHORTEST_S, Math.min(whole ?? Infinity, to + by))], whole);
};

/** The clip under moment `t` cut in two there; null where a piece would be too short, or outside the clips. */
export const splitAt = (clips, facts, t) => {
  const places = placesOf(clips, facts);
  const i = places.findIndex(({ start, length }) => t >= start && t < start + length);
  if (i < 0 || !places[i].known) return null;
  const clip = clips[i];
  const [from, to] = partOf(clip, facts);
  const at = from + (t - places[i].start);
  if (at - from < SHORTEST_S || to - at < SHORTEST_S) return null;
  const whole = secondsOf(clip, facts);
  return [
    ...clips.slice(0, i),
    { ...clip, trim: tidy([from, at], whole) },
    { ...clip, uid: newUid(), trim: tidy([at, to], whole) },
    ...clips.slice(i + 1),
  ];
};

// A clip that would lose more than this part of its picture to fill the frame is shown whole instead
// (the cut engine's rule, extensions/citizen_cane/cane/arrange.py MOST_CROPPED).
const MOST_CROPPED = 0.06;
export const fillsFrame = (fact, aspect) => {
  if (!fact?.width || !fact?.height || !aspect) return true;
  const own = fact.width / fact.height;
  return 1 - Math.min(own, aspect) / Math.max(own, aspect) <= MOST_CROPPED;
};

/** The finished video's frame for these clips: the largest clip's size at the highest rate among them; null while nothing is known. */
export const frameOf = (clips, facts) => {
  const known = (clips || []).map((clip) => facts?.[clip.id]).filter((fact) => fact?.width && fact?.height);
  if (!known.length) return null;
  const largest = known.reduce((best, fact) => (fact.width * fact.height > best.width * best.height ? fact : best));
  return { width: largest.width - (largest.width % 2), height: largest.height - (largest.height % 2), fps: Math.round(Math.max(...known.map((fact) => fact.fps || 0))) || null };
};
