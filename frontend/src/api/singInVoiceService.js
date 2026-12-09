import axios from "axios";

/**
 * "Sing it in my voice": a song's vocal re-sung in a saved voice
 * (plugins/audio_foundry/backends/voice_sing.py). Experimental, and off until
 * its switch in Settings → Voice is turned on; while it is off the backend
 * refuses to start a job.
 */

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

/** `{enabled, installed, install: {id, name}}`: the switch, and the Manage-models row it needs. */
export const getSingSetting = async () => {
  const response = await axios.get(`${API_BASE}/audio-foundry/sing/setting`);
  return response.data;
};

export const setSingSetting = async (enabled) => {
  const response = await axios.post(`${API_BASE}/audio-foundry/sing/setting`, { enabled: Boolean(enabled) });
  return response.data;
};

const said = (data) => {
  const text = data?.message || data?.detail || data?.error;
  if (!text) return null;
  return typeof text === "string" ? text : JSON.stringify(text);
};

/**
 * Re-sing the library song `documentId` in the saved voice `voiceId`
 * (`clone:<clip>`) as an Audio Foundry job, and resolve with its result
 * `{path, document_id, duration_s, meta}` once the job is done.
 *
 * `onProgress({status, stage, percent})` is called on every poll; `percent`
 * is null until the job reports one. Rejects with what the backend or the job
 * answered as the Error's message; a start refused for a missing model also
 * carries `needsInstall` (the Manage-models row id). An Error with `code`
 * ("failed", "job_lost", "cancelled", "left") has no message to show; the
 * caller words it. Aborting `signal` cancels the job. Aborting `leaveSignal`
 * stops watching and lets the job finish: its song is filed in the library.
 */
export const singInSavedVoice = async ({
  documentId, voiceId, keepMelody = true, signal, leaveSignal, onProgress, intervalMs = 1500,
}) => {
  const coded = (code) => Object.assign(new Error(code), { code });
  let job;
  try {
    const response = await axios.post(
      `${API_BASE}/audio-foundry/sing`,
      { document_id: documentId, voice_id: voiceId, keep_melody: Boolean(keepMelody) },
    );
    job = response.data || {};
  } catch (err) {
    const data = err.response?.data;
    const message = said(data);
    if (!message) throw coded("failed");
    throw Object.assign(new Error(message), { needsInstall: data?.needs_install || null });
  }
  return followAudioFoundryJob(job, { signal, leaveSignal, onProgress, intervalMs });
};

/**
 * Follow the Audio Foundry job `job` (`{job_id}`, as a 202 answered) to its
 * end and resolve with its result. `onProgress`, `signal` and `leaveSignal`
 * work as singInSavedVoice describes; so do the codes an Error carries.
 */
export const followAudioFoundryJob = async (job, { signal, leaveSignal, onProgress, intervalMs = 1500 } = {}) => {
  const coded = (code) => Object.assign(new Error(code), { code });
  if (!job?.job_id) throw coded("failed");
  const jobUrl = `${API_BASE}/audio-foundry/jobs/${encodeURIComponent(job.job_id)}`;
  // The start request is not tied to `signal`: abandoning it would leave a
  // queued job with no id to cancel it by.
  const stopIfAsked = () => {
    if (signal?.aborted) {
      axios.post(`${jobUrl}/cancel`).catch(() => {});
      throw coded("cancelled");
    }
    if (leaveSignal?.aborted) throw coded("left");
  };
  let failures = 0;
  for (;;) {
    stopIfAsked();
    await new Promise((resolve) => { setTimeout(resolve, intervalMs); });
    stopIfAsked();
    let state;
    try {
      state = (await axios.get(jobUrl)).data || {};
      failures = 0;
    } catch (err) {
      failures += 1;
      // A job the service no longer knows (it restarted), or a service that
      // stays unreachable, is not coming back with this job.
      if (err.response?.status === 404 || failures >= 20) throw coded("job_lost");
      continue;
    }
    const total = state.progress?.total || 0;
    onProgress?.({
      status: state.status,
      stage: state.progress?.stage || "",
      percent: total > 0 ? Math.round(((state.progress.current || 0) / total) * 100) : null,
    });
    if (state.status === "done") return state.result || {};
    if (state.status === "error") {
      const message = said(state);
      throw message ? new Error(message) : coded("failed");
    }
    if (state.status === "cancelled") throw coded("cancelled");
  }
};
