/**
 * Where the time goes in a spoken turn: speech end, transcript back, camera
 * frame ready, request sent, reply finished, first audio played.
 *
 * Voice turns run one at a time (useVoiceSink queues them), so one open
 * record is enough. Kept in memory only (the last 50 turns), readable from
 * the console as `window.__guaardvarkTurnTimeline` for latency checks.
 */

const MAX_TURNS = 50;
const turns = [];
let open = null;

function now() {
  return Date.now();
}

/** Start a record for a voice turn. `marks` may carry times already known. */
export function beginTurn(id, marks = {}) {
  open = { id, marks: { ...marks } };
  turns.push(open);
  if (turns.length > MAX_TURNS) turns.shift();
  return open;
}

/** The open turn's record, for marks that land after the next turn began (its reply audio). */
export function currentTurn() {
  return open;
}

/** Record when `stage` happened on `record` (the open turn by default), first time only. */
export function markTurn(stage, at = now(), record = open) {
  if (!record || record.marks[stage] !== undefined) return;
  record.marks[stage] = at;
}

/** Attach a value (frame age, model, server timings) to the open turn. */
export function noteTurn(key, value) {
  if (!open) return;
  open[key] = value;
}

export function endTurn() {
  open = null;
}

export function turnTimeline() {
  return turns.map((t) => ({ ...t, marks: { ...t.marks } }));
}

if (typeof window !== "undefined") {
  Object.defineProperty(window, "__guaardvarkTurnTimeline", {
    configurable: true,
    get: turnTimeline,
  });
}
