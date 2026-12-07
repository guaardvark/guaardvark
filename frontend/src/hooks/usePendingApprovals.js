import { useEffect, useSyncExternalStore } from "react";
import { fetchPublishes } from "../api/connectionsService";
import { inboundGuardService } from "../api/inboundGuardService";
import { isActionable } from "../api/heldChanges";
import { fetchQueue as fetchOutreachQueue, fetchWatchedPost } from "../api/outreachService";
import { onDataChanged } from "../api/liveChanges";
import { translate } from "../i18n";

// A pending publish has no Task row until it is approved, so it is invisible to
// the jobs API. The Outreach page and the nav badges both read the publish records
// directly, and share this hook so they cannot disagree about the count. Code
// the inbound guard holds and outreach drafts waiting for approval wait on the
// same person, so they count here too. Approved outreach drafts post from the
// queue on their own and are not counted: nothing about them waits on anyone.
//
// The sidebar, the top nav, the dashboard card and the Outreach page all show
// these numbers, often at once. They share one store: the first reader mounted
// fetches and starts listening, the last one unmounted stops. Nothing is asked
// on a timer: the backend announces a change to publishes, held code or
// outreach (api/liveChanges.js) and only that part is fetched again.
const LIMIT = 200;
const TOPIC_SECTION = {
  publishes: "publishes",
  inbound_scans: "held",
  outreach: "outreach",
  outreach_post: "watched",
  agent_screen: "watched",
};

let state = {
  pending: [],
  held: [],
  outreach: [],
  outreachWaiting: [],
  watched: null,
  loading: true,
  heldLoading: true,
  outreachLoading: true,
  error: null,
};
const listeners = new Set();
let stopListening = null;
// Readers that asked for desktop notifications (the Outreach page, when the
// person turned them on). Notify on a rising edge only: a fetch that finds the
// same queue is not news, and the first fetch only sets the baseline.
let notifyReaders = 0;
let previousCount = null;
let previousHeld = null;
let previousDrafts = null;
// A refresh after an action and one after an announcement can overlap; the
// answer to the request sent last wins, whichever arrives first.
const sent = { publishes: 0, held: 0, outreach: 0, watched: 0 };

const setState = (patch) => {
  state = { ...state, ...patch };
  listeners.forEach((listener) => listener());
};

const latest = (section, seq) => seq === sent[section];

async function refreshHeld() {
  const seq = ++sent.held;
  try {
    const res = await inboundGuardService.listScans("open", LIMIT, { git: false });
    const rows = (res?.data?.scans || []).filter(isActionable);
    if (latest("held", seq)) {
      setState({ held: rows, heldLoading: false });
      const previous = previousHeld;
      previousHeld = rows.length;
      if (notifyReaders > 0 && previous !== null && rows.length > previous) {
        raiseHeldNotification(rows.length - previous, rows);
      }
    }
    return rows;
  } catch {
    // The guard may be off or the route refused; publishes still count.
    if (latest("held", seq)) setState({ heldLoading: false });
    return null;
  }
}

async function refreshOutreachQueue() {
  const seq = ++sent.outreach;
  try {
    const rows = await fetchOutreachQueue();
    if (latest("outreach", seq)) {
      const drafts = Array.isArray(rows) ? rows : [];
      setState({ outreach: drafts, outreachLoading: false });
      const previous = previousDrafts;
      previousDrafts = drafts.length;
      if (notifyReaders > 0 && previous !== null && drafts.length > previous) {
        raiseDraftNotification(drafts.length - previous, drafts);
      }
    }
    return rows;
  } catch {
    // Outreach routes answer only this machine without an API key.
    if (latest("outreach", seq)) setState({ outreachLoading: false });
    return null;
  }
}

/**
 * The posting queue: approved drafts in line, the post running now, how the
 * last one ended and whether the Agent Screen is streaming.
 */
async function refreshWatched() {
  const seq = ++sent.watched;
  const watched = await fetchWatchedPost().catch(() => null);
  if (latest("watched", seq)) {
    setState({
      watched,
      outreachWaiting: Array.isArray(watched?.waiting) ? watched.waiting : [],
    });
  }
  return watched;
}

const refreshOutreach = async () =>
  (await Promise.all([refreshOutreachQueue(), refreshWatched()]))[0];

async function refreshPublishes() {
  const seq = ++sent.publishes;
  try {
    const rows = await fetchPublishes({
      status: "awaiting_approval",
      limit: LIMIT,
    });
    if (latest("publishes", seq)) {
      setState({ pending: rows, error: null, loading: false });
      const previous = previousCount;
      previousCount = rows.length;
      if (notifyReaders > 0 && previous !== null && rows.length > previous) {
        raiseDesktopNotification(rows.length - previous, rows);
      }
    }
    return rows;
  } catch (err) {
    if (latest("publishes", seq)) {
      setState({
        error: err?.message || translate("messages.approvals.loadFailed"),
        loading: false,
      });
    }
    return null;
  }
}

/** Ask again now, after an action changed what is waiting. Resolves to the publishes. */
const refresh = async () =>
  (await Promise.all([refreshPublishes(), refreshHeld(), refreshOutreach()]))[0];

function subscribe(listener) {
  listeners.add(listener);
  if (listeners.size === 1) {
    refresh();
    const sectionRefresh = {
      publishes: refreshPublishes,
      held: refreshHeld,
      outreach: refreshOutreach,
      watched: refreshWatched,
    };
    stopListening = onDataChanged(Object.keys(TOPIC_SECTION), (topics) => {
      // null: the connection came back and anything may have changed.
      if (topics === null) {
        refresh();
        return;
      }
      new Set(topics.map((t) => TOPIC_SECTION[t])).forEach((section) => sectionRefresh[section]());
    });
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && stopListening) {
      stopListening();
      stopListening = null;
    }
  };
}

const getSnapshot = () => state;

/**
 * Track publishes awaiting approval and code changes the inbound guard holds.
 *
 * @param {object}  options
 * @param {boolean} options.notify  raise a desktop notification when a count rises
 * @returns {{count: number, outreachCount: number, heldCount: number, pending: object[], held: object[], outreach: object[],
 *            outreachWaiting: object[], watched: object|null, loading: boolean,
 *            heldLoading: boolean, error: string|null, refresh: function,
 *            refreshWatched: function}}
 */
export const usePendingApprovals = ({ notify = false } = {}) => {
  const current = useSyncExternalStore(subscribe, getSnapshot);

  useEffect(() => {
    if (!notify) return undefined;
    notifyReaders += 1;
    return () => {
      notifyReaders -= 1;
    };
  }, [notify]);

  return {
    count: current.pending.length + current.held.length + current.outreach.length,
    // The same total, split by the page that acts on it.
    outreachCount: current.pending.length + current.outreach.length,
    heldCount: current.held.length,
    ...current,
    refresh,
    refreshWatched,
  };
};

function raiseDraftNotification(added, rows) {
  if (typeof window === "undefined" || !("Notification" in window)) return;
  if (Notification.permission !== "granted") return;
  // The queue lists the oldest first; the newest draft is the news.
  const newest = rows[rows.length - 1];
  try {
    new Notification(
      translate("messages.approvals.draftWaiting", { count: added }),
      { body: newest?.platform || "", tag: "guaardvark-outreach-drafts" },
    );
  } catch {
    // Same as publishes: the badge is the guaranteed signal.
  }
}

function raiseHeldNotification(added, rows) {
  if (typeof window === "undefined" || !("Notification" in window)) return;
  if (Notification.permission !== "granted") return;
  try {
    new Notification(
      translate("messages.approvals.heldWaiting", { count: added }),
      { body: rows[0]?.subject || "", tag: "guaardvark-held-code" },
    );
  } catch {
    // Same as publishes: the badge is the guaranteed signal.
  }
}

/** Best-effort desktop notification. Silent when unsupported or not granted. */
function raiseDesktopNotification(added, rows) {
  if (typeof window === "undefined" || !("Notification" in window)) return;
  if (Notification.permission !== "granted") return;
  const newest = rows[0];
  const detail = newest
    ? `${newest.platform}${newest.title ? ` · ${newest.title}` : ""}`
    : "";
  try {
    new Notification(
      translate("messages.approvals.publishWaiting", { count: added }),
      { body: detail, tag: "guaardvark-publish-approvals" },
    );
  } catch {
    // Some browsers throw for constructed notifications outside a service
    // worker. The badge is the guaranteed signal; this is an enhancement.
  }
}

/** True once the browser will actually show notifications. */
export const desktopNotificationsAvailable = () =>
  typeof window !== "undefined" && "Notification" in window;

export const desktopNotificationsGranted = () =>
  desktopNotificationsAvailable() && Notification.permission === "granted";

/** Ask for permission. Must be called from a user gesture, never on load. */
export const requestDesktopNotifications = async () => {
  if (!desktopNotificationsAvailable()) return false;
  if (Notification.permission === "granted") return true;
  if (Notification.permission === "denied") return false;
  const result = await Notification.requestPermission();
  return result === "granted";
};
