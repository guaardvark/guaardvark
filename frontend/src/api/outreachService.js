/**
 * Shared Outreach API client — used by OutreachPage and /outreach slash.
 */

const BASE_URL = import.meta.env.VITE_API_BASE_URL || "/api";

async function parseError(res) {
  const body = await res.json().catch(() => ({}));
  return body.error || body.message || `HTTP ${res.status}`;
}

async function request(path, options = {}) {
  const res = await fetch(`${BASE_URL}/social-outreach${path}`, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    throw new Error(await parseError(res));
  }
  if (res.status === 204) return null;
  return res.json();
}

export function getOutreachBaseUrl() {
  return BASE_URL;
}

export function fetchStatus() {
  return request("/status");
}

export async function fetchDraftPage(path, page) {
  const data = await request('/' + path + '?page=' + page);
  // Older servers only return a single page.
  return Array.isArray(data) ? { items: data, total: data.length, page_size: Math.max(1, data.length) } : data;
}

export function previewRejection() {
  return request("/rejection-preview");
}

export function rejectConfirmed(revision) {
  return request("/reject-confirmed", { method: "POST", body: JSON.stringify({ revision }) });
}

export function fetchQueue() {
  return request("/queue");
}

export function fetchApproved() {
  return request("/approved");
}

// `hideCleared` leaves out the finished rows Clear took off the History card.
export function fetchAudit(limit = 100, { hideCleared = false } = {}) {
  return request(`/audit?limit=${limit}${hideCleared ? "&hide_cleared=1" : ""}`);
}

export function fetchSnippets() {
  return request("/snippets");
}

// The local "what you promote" profile behind drafts, links and snippets.
export function fetchProfile() {
  return request("/profile");
}

export function saveProfile(profile) {
  return request("/profile", {
    method: "PUT",
    body: JSON.stringify({ profile }),
  });
}

// The materials bin: the links and videos outreach may share, with use counts.
export function fetchMaterials() {
  return request("/materials");
}

export function saveMaterials(items) {
  return request("/materials", { method: "PUT", body: JSON.stringify({ items }) });
}

export function enableOutreach() {
  return request("/enable", { method: "POST" });
}

export function killOutreach() {
  return request("/kill", { method: "POST" });
}

// The stop on ALL public posting (outreach and Connections), separate from
// the outreach Enabled switch.
export function stopAllPosting() {
  return request("/stop-posting", { method: "POST" });
}

export function resumePosting() {
  return request("/resume-posting", { method: "POST" });
}

export function regradeDraft(id, revision) {
  return request(`/drafts/${id}/regrade`, { method: "POST", body: JSON.stringify({ revision }) });
}

export function approveDraft(id, draftText, revision) {
  const body = { revision };
  if (draftText != null) body.draft_text = draftText;
  return request(`/approve/${id}`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

// Takes an approved draft out of the posting queue, back to waiting for approval.
export function unapproveDraft(id) {
  return request(`/unapprove/${id}`, { method: "POST", body: "{}" });
}

export function rejectDraft(id) {
  return request(`/reject/${id}`, { method: "POST", body: "{}" });
}

// Rejects every draft waiting on a person. scope: "drafted" (waiting for
// approval), "approved" (in the posting queue) or "all".
export function rejectAllDrafts(scope = "all") {
  return request("/reject-all", { method: "POST", body: JSON.stringify({ scope }) });
}

// Hides every finished row from the History card; nothing is deleted.
export function clearHistory() {
  return request("/clear-history", { method: "POST", body: "{}" });
}

// Approved Reddit, YouTube and Facebook drafts post from a queue, one at a
// time. This reads the post running now, how the last one ended, the approved
// drafts in line and whether the Agent Screen is streaming.
export function fetchWatchedPost() {
  return request("/post-now");
}

// "Post now": posts one approved draft ahead of the queue.
export function postNow(id) {
  return request(`/post-now/${id}`, { method: "POST", body: "{}" });
}

// Platforms that post through the agent browser and whether it is signed in to each.
export function fetchBrowserAccounts() {
  return request("/browser-accounts");
}

// Opens the platform's sign-in page in the agent browser, for the Agent Screen.
export function openBrowserSignIn(platform) {
  return request(`/browser-accounts/${encodeURIComponent(platform)}/sign-in`, { method: "POST", body: "{}" });
}

// The rows with these ids as a person reads them: `text` is what would post.
export function fetchDraftsByIds(ids) {
  return request(`/drafts?ids=${(ids || []).join(",")}`);
}

// Where a run started by executeIntent stands; `follow` is the value that
// answer carried ({ task_ids, after_id, platform }).
export function fetchRunResult(follow) {
  const params = new URLSearchParams({
    task_ids: (follow.task_ids || []).join(","),
    after_id: String(follow.after_id ?? 0),
  });
  if (follow.platform) params.set("platform", follow.platform);
  return request(`/run-result?${params.toString()}`);
}

// A one-at-a-time review in a chat (see components/chat/outreachReview.js).
// `body` is { session_id, follow | draft_ids | waiting, platform }.
export function startReview(body) {
  return request("/review/start", { method: "POST", body: JSON.stringify(body) });
}

export function fetchReview(sessionId) {
  return request(`/review?session_id=${encodeURIComponent(sessionId)}`);
}

// Reads a chat message as the answer to the draft on show. Posts nothing:
// a "yes" answers with `post`, which postReview then carries out.
export function answerReview(body) {
  return request("/review/answer", { method: "POST", body: JSON.stringify(body) });
}

export function postReview(body) {
  return request("/review/post", { method: "POST", body: JSON.stringify(body) });
}

// The rhythm watched posts are typed with, and learning it from a recording
// of key classes and times (TypingRhythmCard).
export function fetchTypingRhythm() {
  return request("/typing-rhythm");
}

export function saveTypingRhythm(events) {
  return request("/typing-rhythm", { method: "POST", body: JSON.stringify({ events }) });
}

export function clearTypingRhythm() {
  return request("/typing-rhythm", { method: "DELETE" });
}

// Infographics outreach may attach to a post (InfographicKeepersCard). An
// item is usable only when it is a keeper and the text read back from the
// rendered image matched what was asked for.
export async function fetchOutreachInfographics({ keepers = false } = {}) {
  const out = await request(`/infographics${keepers ? "?keepers=1" : ""}`);
  if (Array.isArray(out)) return out;
  return out?.items || out?.data?.items || [];
}

export function setInfographicKeeper(documentId, keep) {
  return request(`/infographics/${documentId}/keep`, {
    method: "POST",
    body: JSON.stringify({ keep: Boolean(keep) }),
  });
}

// Starts a new read-back; the item may answer with status "reading".
export function rereadInfographic(documentId) {
  return request(`/infographics/${documentId}/readback`, { method: "POST", body: "{}" });
}

// The API sends image paths as "/api/..."; this puts them on the base URL the
// rest of the client calls.
export function outreachMediaUrl(path) {
  if (!path || typeof path !== "string") return "";
  return path.startsWith("/api/") ? `${BASE_URL}${path.slice(4)}` : path;
}

export function patchDraft(id, payload) {
  return request(`/drafts/${id}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function createDraft(payload) {
  return request("/drafts", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function draftComment(payload) {
  return request("/draft-comment", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function scoutUrl(url) {
  return request("/scout-url", {
    method: "POST",
    body: JSON.stringify({ url }),
  });
}

export function fetchMeta(url) {
  return request("/fetch-meta", {
    method: "POST",
    body: JSON.stringify({ url }),
  });
}

export function runPass(payload) {
  return request("/run-pass", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function executeIntent(payload) {
  return request("/intent", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export default {
  getOutreachBaseUrl,
  fetchStatus,
  fetchQueue,
  fetchApproved,
  fetchAudit,
  fetchSnippets,
  fetchProfile,
  saveProfile,
  enableOutreach,
  killOutreach,
  stopAllPosting,
  resumePosting,
  approveDraft,
  regradeDraft,
  rejectDraft,
  rejectAllDrafts,
  previewRejection,
  rejectConfirmed,
  clearHistory,
  fetchWatchedPost,
  postNow,
  fetchOutreachInfographics,
  setInfographicKeeper,
  rereadInfographic,
  outreachMediaUrl,
  patchDraft,
  createDraft,
  draftComment,
  scoutUrl,
  fetchMeta,
  runPass,
  executeIntent,
};

export function fetchOpportunities(taskId) {
  return request(taskId ? `/opportunities?task_id=${taskId}` : "/opportunities");
}

export function updateOpportunity(item, action) {
  return request(`/opportunities/${item.id}/${action}`, {
    method: "POST",
    body: JSON.stringify({ revision: item.revision }),
  });
}

export function unmuteCommunity(entry) {
  return request("/opportunities/unmute", { method: "POST", body: JSON.stringify(entry) });
}
