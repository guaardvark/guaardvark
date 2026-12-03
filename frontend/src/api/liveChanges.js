// Hear when data changes on the backend, instead of asking on a timer.
//
// The backend announces "data:changed" with a topic (backend/utils/
// live_changes.py) after a commit that writes a watched table, or when a value
// kept outside the database changes. The event carries no data; the listener
// fetches what it shows through the usual routes.
//
// An announcement sent while this tab was disconnected is not repeated, so the
// listener is also called once each time the connection comes back.

import { openSocket } from "./sharedSocket";

export const CHANGE_EVENT = "data:changed";

/**
 * Call `onChange(topics)` when any of `topics` changes, and `onChange(null)`
 * after a reconnect (anything may have changed meanwhile). Changes that arrive
 * within `settleMs` of each other are delivered together, so a burst of
 * commits costs one fetch. Returns a function that stops listening.
 *
 * @param {string[]} topics
 * @param {(topics: string[] | null) => void} onChange
 * @param {{settleMs?: number}} [options]
 */
export function onDataChanged(topics, onChange, { settleMs = 250 } = {}) {
  const wanted = new Set(topics);
  const socket = openSocket();
  let pending = new Set();
  let resync = false;
  let timer = null;
  let connectedOnce = false;

  const deliver = () => {
    timer = null;
    const all = resync;
    const changed = [...pending];
    pending = new Set();
    resync = false;
    onChange(all ? null : changed);
  };
  const schedule = () => {
    if (timer === null) timer = setTimeout(deliver, settleMs);
  };

  socket.on("connect", () => {
    socket.emit("subscribe_changes");
    if (connectedOnce) {
      resync = true;
      schedule();
    }
    connectedOnce = true;
  });
  socket.on(CHANGE_EVENT, (payload) => {
    const topic = payload?.topic;
    if (!wanted.has(topic)) return;
    pending.add(topic);
    schedule();
  });

  return () => {
    if (timer !== null) clearTimeout(timer);
    socket.disconnect();
  };
}
