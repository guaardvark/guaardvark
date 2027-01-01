import { BASE_URL, handleResponse } from "./apiClient";

// Readers of the waiting-fixes count (the navigation badge) hear at once when
// a call here changes a fix, without waiting for the backend's announcement.
const fixListeners = new Set();
export const onFixesChanged = (listener) => {
  fixListeners.add(listener);
  return () => fixListeners.delete(listener);
};
const fixesChanged = (result) => {
  fixListeners.forEach((listener) => listener());
  return result;
};

export const selfImprovementService = {
  async getStatus() {
    const res = await fetch(`${BASE_URL}/self-improvement/status`);
    return handleResponse(res);
  },

  async toggle(enabled) {
    const res = await fetch(`${BASE_URL}/self-improvement/toggle`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    });
    return handleResponse(res);
  },

  // Whether a clean self-check goes on to work on a System Map finding.
  async setMapFindings(enabled) {
    const res = await fetch(`${BASE_URL}/self-improvement/map-findings`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    });
    return handleResponse(res);
  },

  async lockCodebase(locked) {
    const res = await fetch(`${BASE_URL}/self-improvement/lock-codebase`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ locked }),
    });
    return handleResponse(res);
  },

  async getRuns(limit = 20, offset = 0) {
    const res = await fetch(`${BASE_URL}/self-improvement/runs?limit=${limit}&offset=${offset}`);
    return handleResponse(res);
  },

  async triggerRun() {
    const res = await fetch(`${BASE_URL}/self-improvement/trigger`, { method: "POST" });
    return handleResponse(res);
  },

  async cancelScan(scanId) {
    const res = await fetch(
      `${BASE_URL}/self-improvement/scans/${encodeURIComponent(scanId)}/cancel`,
      { method: "POST" },
    );
    return handleResponse(res);
  },

  async submitTask(description, targetFiles = [], priority = "medium") {
    const res = await fetch(`${BASE_URL}/self-improvement/task`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ description, target_files: targetFiles, priority }),
    });
    return handleResponse(res);
  },

  // { waiting }: fixes still waiting on a person, counted on the server.
  // With detail, also { out_of_date, finished }: what Reject out of date and
  // Clear act on, beyond the rows a list call returns.
  async countWaitingFixes({ detail = false } = {}) {
    const res = await fetch(`${BASE_URL}/self-improvement/pending-fixes/count${detail ? "?detail=1" : ""}`);
    return handleResponse(res);
  },

  async listPendingFixes({ status, limit = 50 } = {}) {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    if (limit) params.set("limit", String(limit));
    const query = params.toString();
    const res = await fetch(
      `${BASE_URL}/self-improvement/pending-fixes${query ? `?${query}` : ""}`,
    );
    return handleResponse(res);
  },

  async approveFix(fixId, { reviewer = "user", notes = "" } = {}) {
    const res = await fetch(`${BASE_URL}/self-improvement/pending-fixes/${fixId}/approve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reviewer, notes }),
    });
    return fixesChanged(await handleResponse(res));
  },

  async rejectFix(fixId, { reviewer = "user", notes = "" } = {}) {
    const res = await fetch(`${BASE_URL}/self-improvement/pending-fixes/${fixId}/reject`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reviewer, notes }),
    });
    return fixesChanged(await handleResponse(res));
  },

  // acceptChangedFile: the person was told the file changed after the fix
  // was written and applies it anyway. Without it the server refuses such a fix.
  async applyFix(fixId, { acceptChangedFile = false } = {}) {
    const res = await fetch(`${BASE_URL}/self-improvement/pending-fixes/${fixId}/apply`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ accept_changed_file: acceptChangedFile }),
    });
    return fixesChanged(await handleResponse(res));
  },

  // Rejects every fix still waiting, approved ones included; with
  // only: "out_of_date", just the ones that no longer fit the code.
  async rejectAllFixes({ only, reviewer = "user", notes = "" } = {}) {
    const res = await fetch(`${BASE_URL}/self-improvement/pending-fixes/reject-all`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ only, reviewer, notes }),
    });
    return fixesChanged(await handleResponse(res));
  },

  // Takes applied and rejected fixes off the list; nothing is undone.
  async clearFinishedFixes() {
    const res = await fetch(`${BASE_URL}/self-improvement/pending-fixes/clear`, { method: "POST" });
    return fixesChanged(await handleResponse(res));
  },
};
