// Live counts for the badge keys that catalog entries name (`badge: "..."`).
// A distribution replaces this file the way it replaces brand.jsx. It is a
// separate file because a brand's hook will import the app store and API
// services, and those import brand.jsx — putting the hook on the brand object
// would make that a cycle. The hook is called once per render of the
// navigation and returns { badgeKey: count }.
import { useMemo, useSyncExternalStore } from "react";
import { onFixesChanged, selfImprovementService } from "../api/selfImprovementService";
import { onDataChanged } from "../api/liveChanges";

// The sidebar and the top navigation show the same count, so they share one
// store: the first reader mounted fetches and starts listening, the last one
// unmounted stops. The count is read again when a fix is acted on in this tab
// (onFixesChanged), when the backend announces a change to the fixes, and on a
// slow timer for a backend that announces nothing (no Redis).
const PENDING_FIXES_POLL_MS = 120000;

let pendingFixes = 0;
const listeners = new Set();
let stop = null;
// A read after an action and one from the timer can overlap; the answer to
// the request sent last wins.
let sent = 0;

const read = () => {
  const seq = ++sent;
  return selfImprovementService
    .countWaitingFixes()
    .then((res) => {
      if (seq !== sent) return;
      const next = Number(res?.data?.waiting) || 0;
      if (next === pendingFixes) return;
      pendingFixes = next;
      listeners.forEach((listener) => listener());
    })
    .catch(() => {});
};

/** Read the counts again now, after something changed what is waiting. */
export const refreshNavBadges = read;

function subscribe(listener) {
  listeners.add(listener);
  if (listeners.size === 1) {
    read();
    const timer = setInterval(read, PENDING_FIXES_POLL_MS);
    const stopActions = onFixesChanged(read);
    const stopAnnouncements = onDataChanged(["pending_fixes"], read);
    stop = () => {
      clearInterval(timer);
      stopActions();
      stopAnnouncements();
    };
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && stop) {
      stop();
      stop = null;
    }
  };
}

const getSnapshot = () => pendingFixes;

export const useNavBadgeCounts = () => {
  const count = useSyncExternalStore(subscribe, getSnapshot);
  return useMemo(() => ({ pendingFixes: count }), [count]);
};
