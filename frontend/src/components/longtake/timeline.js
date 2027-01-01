export const forward = ["pull_back", "pan_left", "pan_right", "crane_up", "crane_down"];
const vectors = { pan_left: [-1, 0], pan_right: [1, 0], crane_up: [0, -1], crane_down: [0, 1] };
export const clamp = (x, low = 0, high = 1) => Math.max(low, Math.min(x, high));

export function schedule(segments, layout) {
  let end = 0;
  return segments.map((seg) => {
    const start = end;
    end += (seg.frames ?? layout.frames_per_segment - 1) / layout.fps;
    return { ...seg, start, end };
  });
}

export function pose(leg, seconds, move, settings, shift, zoom) {
  const { turn, start, end, ease } = leg;
  const u = turn ? clamp((seconds - start - turn.start_s) / turn.length_s) : clamp((seconds - start) / (end - start));
  const p = ease === "in" ? u * u : ease === "out" ? u * (2 - u) : u;
  const direction = leg.direction || move;
  if (["push_in", "pull_back"].includes(direction)) {
    const z = settings.nest_zoom || zoom;
    const factor = z ** (direction === "push_in" ? p : 1 - p);
    const origin = (settings.nest_anchor || [0.5, 0.5]).map((v) =>
      clamp((v - 0.5 / z) / (1 - 1 / z)) * 100 + "%").join(" ");
    const enlarged = { transformOrigin: origin, transform: `scale(${factor})` };
    const inset = { transformOrigin: origin, transform: `scale(${factor / z})` };
    return direction === "push_in" ? [enlarged, { ...inset, opacity: p }] : [{ ...inset, opacity: 1 - p, zIndex: 1 }, enlarged];
  }
  if (vectors[direction]) {
    const [x, y] = vectors[direction];
    const travel = 100 * (settings.shift_step ?? shift.default_steps[direction]);
    return [-p, 1 - p].map((f) => ({ transform: `translate(${f * travel * x}%, ${f * travel * y}%)` }));
  }
  return [{}, { opacity: p }];
}

// The marks of the strip under the player, and how many of them stand out. On a described video
// (separate shots) the quick steps inside a shot are its action, so only its joins and cuts are marked.
export function stripMarks(seams, described = false) {
  const ratio = Number(seams?.flag_ratio);
  const mark = (kind) => (row) => ({
    ...row, kind, hot: typeof row.flagged === "boolean" ? row.flagged : Number(row.ratio) > ratio,
  });
  const joins = (seams?.rows || []).filter((row) => row.ratio != null).map(mark("join"));
  const jumps = described ? [] : (seams?.hardest_jumps || []).map(mark("jump"));
  // Where the video is meant to cut: shown, never judged.
  const cuts = (seams?.cuts || []).map((frame) => ({ frame, kind: "cut", hot: false }));
  return { marks: [...joins, ...jumps, ...cuts], standOut: (described ? joins : jumps).filter((row) => row.hot).length };
}

export function issues(take, duration) {
  const { seams, plan, layout } = take;
  if (!seams?.frames || !duration) return [];
  const points = new Map();
  const turns = take.final_stale ? [] : schedule(plan.segments, layout).filter((leg) => leg.turn);
  for (const row of [...(seams.rows || []), ...(seams.hardest_jumps || []), ...(seams.extended?.rows || [])]) {
    const at = duration * row.frame / seams.frames;
    const flags = points.get(at) || new Set();
    if (row.flagged || row.ratio > seams.flag_ratio) flags.add("jump");
    for (const flag of row.flags || []) flags.add(flag);
    if (flags.size) points.set(at, flags);
  }
  return [...points].sort(([a], [b]) => a - b).map(([at, flags]) => ({
    at, flags: [...flags], planned: turns.some(({ start, turn }) =>
      at >= start + turn.start_s - 0.25 && at <= start + turn.start_s + turn.length_s + 0.25),
  }));
}

// Review cues only. A lighting change or a completely new view can be intentional.
export function comparePixels(a, b) {
  let light = 0, diff = 0;
  for (let i = 0; i < a.length; i += 4) {
    const delta = (b[i] - a[i]) * 0.299 + (b[i + 1] - a[i + 1]) * 0.587 + (b[i + 2] - a[i + 2]) * 0.114;
    light += delta;
    diff += Math.abs(delta);
  }
  const n = a.length / 4;
  if (Math.abs(light / n) > 35) return "lighting";
  if (diff / n > 65) return "composition";
  return null;
}
