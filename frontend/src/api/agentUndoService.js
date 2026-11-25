import { BASE_URL, handleResponse } from "./apiClient";

/** File changes agent tools made, newest first (the holding folder keeps the last 50). */
export const listAgentUndo = async ({ sessionId, runId, limit = 50 } = {}) => {
  const query = new URLSearchParams({ limit: String(limit) });
  if (sessionId) query.set("session_id", sessionId);
  if (runId) query.set("run_id", runId);
  return handleResponse(await fetch(`${BASE_URL}/agent-undo?${query}`), { quiet: true });
};

export const getAgentUndo = async (id) =>
  handleResponse(await fetch(`${BASE_URL}/agent-undo/${encodeURIComponent(id)}`), { quiet: true });

/**
 * Put back what one tool call changed. Without force, a file that changed
 * since is left alone and the error names it (status 409, error.data.conflicts).
 */
export const undoAgentAction = async (id, { force = false } = {}) =>
  handleResponse(await fetch(`${BASE_URL}/agent-undo/${encodeURIComponent(id)}/undo`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ force }),
  }));
