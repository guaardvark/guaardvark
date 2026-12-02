import axios from "axios";

/**
 * Audio Foundry calls shared by the Audio Studio and the Cast page.
 *
 * A clip is addressed by its file name (`me.wav`), which stays unambiguous
 * when two clips share a name without the extension (`me.wav`, `me.mp3`);
 * the backend also accepts the clip id. Clip mutations send JSON
 * `{confirmed: true}`, after the person confirmed in a dialog.
 */

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

const clipPath = (clip) =>
  `${API_BASE}/audio-foundry/voice-clips/${encodeURIComponent(clip?.filename || clip?.id || "")}`;

/** URL an <audio> element plays the clip from. */
export const voiceClipAudioUrl = (clip) => `${clipPath(clip)}/download`;

/**
 * The voice catalog: `{kokoro: {default, groups: [{label, voices: [{id, label, installed}]}]}}`.
 * Answered from the checkout (with `plugin_running: false`) while Audio
 * Foundry is stopped, so it lists the voices either way.
 */
export const getVoiceCatalog = async () => {
  const response = await axios.get(`${API_BASE}/audio-foundry/voices`);
  return response.data;
};

/** Record consent for a clip already imported. */
export const confirmVoiceClipConsent = async (clip) => {
  const response = await axios.post(`${clipPath(clip)}/consent`, { confirmed: true });
  return response.data;
};

/** Remove the clip's consent record; the clip stays and cannot be cloned. */
export const withdrawVoiceClipConsent = async (clip) => {
  const response = await axios.delete(`${clipPath(clip)}/consent`, { data: { confirmed: true } });
  return response.data;
};

/**
 * Delete the clip and its consent record. Needs the Guaardvark machine or
 * this install's API key; a refusal carries `authRefused` (apiAuth.js).
 */
export const deleteVoiceClip = async (clip) => {
  const response = await axios.delete(clipPath(clip), { data: { confirmed: true } });
  return response.data;
};

/**
 * Write a song with the local chat model: `{description, style?, lyrics?,
 * mode?: "write"|"rewrite", structure?: [str], instrumental?, language?, seed?}`
 * resolves with `{title, style, lyrics, language, seed, model, notes, fallback,
 * seconds}` (plus `reason` when `fallback` is true: the chat model did not
 * answer and nothing was written). Send the returned seed back to recall a
 * take (close, not always identical); leave it out for a new one. No audio
 * is made.
 */
export const writeSong = async (payload) => {
  const response = await axios.post(`${API_BASE}/audio-foundry/write-song`, payload);
  return response.data;
};

const speechFailure = (data) => {
  const said = data?.message || data?.detail || data?.error;
  if (!said) return null;
  return typeof said === "string" ? said : JSON.stringify(said);
};

/**
 * Speak `text` in a saved voice (`clone:<clip>`) as an Audio Foundry job and
 * resolve with its result `{path, document_id, duration_s, ...}` once the job
 * is done. Rejects with what the backend or the job answered (service not
 * running, consent withdrawn) as the Error's message. An Error with `code`
 * ("failed" when nothing was answered, "job_lost", "cancelled") has no
 * message to show; the caller words it. Aborting `signal` cancels the job.
 */
export const speakLineInSavedVoice = async ({ text, voiceId, signal, intervalMs = 1000 }) => {
  const coded = (code) => Object.assign(new Error(code), { code });
  let job;
  try {
    const response = await axios.post(
      `${API_BASE}/audio-foundry/generate/voice`,
      { text, voice_id: voiceId, async: true, queue: true },
      { signal },
    );
    job = response.data || {};
  } catch (err) {
    if (signal?.aborted) throw coded("cancelled");
    const said = speechFailure(err.response?.data);
    throw said ? new Error(said) : coded("failed");
  }
  if (job.path) return job;
  if (!job.job_id) throw coded("failed");
  const jobUrl = `${API_BASE}/audio-foundry/jobs/${encodeURIComponent(job.job_id)}`;
  let failures = 0;
  for (;;) {
    await new Promise((resolve) => { setTimeout(resolve, intervalMs); });
    if (signal?.aborted) {
      axios.post(`${jobUrl}/cancel`).catch(() => {});
      throw coded("cancelled");
    }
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
    if (state.status === "done") return state.result || {};
    if (state.status === "error") {
      const said = speechFailure(state);
      throw said ? new Error(said) : coded("failed");
    }
    if (state.status === "cancelled") throw coded("cancelled");
  }
};

/**
 * Write a song's lyrics with the local chat model, or finish the ones given.
 * `payload`: `{description, style, lyrics, mode: "write"|"rewrite", structure,
 * instrumental, language, seed}`; `mode` "rewrite" keeps what `lyrics` says
 * and completes it. Resolves with `{title, style, lyrics, language, seed,
 * model, notes, fallback}`; `fallback` says the chat model was not used and why.
 */
export const writeSong = async (payload) => {
  const response = await axios.post(`${API_BASE}/audio-foundry/write-song`, payload);
  return response.data;
};
