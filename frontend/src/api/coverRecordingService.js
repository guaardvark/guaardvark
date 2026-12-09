import axios from "axios";

import { followAudioFoundryJob } from "./singInVoiceService";

/**
 * "Cover my recording": ACE-Step 1.5 plays a library recording again in the
 * style asked for, at the recording's length (issue #507).
 */

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

const said = (data) => {
  const text = data?.message || data?.detail || data?.error;
  if (!text) return null;
  return typeof text === "string" ? text : JSON.stringify(text);
};

/**
 * Cover the library recording `documentId` and resolve with the result
 * `{path, document_id, duration_s, meta}`. `strength` (0..1) is how closely
 * the cover follows the recording. Progress, `signal`, `leaveSignal` and the
 * codes an Error carries work as in singInSavedVoice; a refused start for a
 * model that is not installed carries `needsInstall`.
 */
export const coverRecording = async ({
  documentId, stylePrompt, lyrics = "", strength, signal, leaveSignal, onProgress, intervalMs = 1500,
}) => {
  let answer;
  try {
    const response = await axios.post(`${API_BASE}/audio-foundry/generate/music`, {
      model: "ace-step-1.5",
      cover_document_id: documentId,
      cover_strength: strength,
      style_prompt: stylePrompt,
      lyrics,
      async: true,
    });
    answer = response.data || {};
  } catch (err) {
    const data = err.response?.data;
    const message = said(data);
    if (!message) throw Object.assign(new Error("failed"), { code: "failed" });
    throw Object.assign(new Error(message), { needsInstall: data?.needs_install || null });
  }
  // A short recording is answered at once; a longer one becomes a job.
  if (!answer.job_id) return answer;
  return followAudioFoundryJob(answer, { signal, leaveSignal, onProgress, intervalMs });
};
