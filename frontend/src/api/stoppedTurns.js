/**
 * Which chat turns were stopped, so their late events are ignored.
 *
 * A stopped turn still sends its chat:complete (with what it wrote before the
 * stop). When the next message goes out at once, as a queued voice turn does,
 * that event can arrive after the new reply's bubble is listening, and the
 * bubble would show the stopped reply as its own. Events carry the turn's
 * request_id; one that names a stopped turn belongs to no open bubble.
 */

const lastSent = new Map(); // session id -> request id of its latest turn
const stopped = new Set();
const MAX_STOPPED = 200;

/** The backend acknowledged a turn for this session under this id. */
export function noteTurnSent(sessionId, requestId) {
  if (sessionId && requestId) lastSent.set(sessionId, requestId);
}

/** The session's latest turn was stopped. */
export function noteTurnStopped(sessionId) {
  const requestId = lastSent.get(sessionId);
  if (!requestId) return;
  stopped.add(requestId);
  if (stopped.size > MAX_STOPPED) stopped.delete(stopped.values().next().value);
}

/** True for an event from a turn that was stopped. */
export function isStoppedTurn(requestId) {
  return Boolean(requestId) && stopped.has(requestId);
}

/** For tests. */
export function resetStoppedTurns() {
  lastSent.clear();
  stopped.clear();
}
