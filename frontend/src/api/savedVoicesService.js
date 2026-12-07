import axios from "axios";

/**
 * Saved voices: reference clips with a consent record, spoken with as
 * `voice_id: "clone:<clip file>"` (plugins/audio_foundry/backends/saved_voices.py).
 * Clip rows come from GET /audio-foundry/voice-clips:
 * `{id, filename, display_name, voice_id, source, default_for, path, size_bytes, consented}`.
 * `default_for`: the languages the voice speaks when a request names one and no voice.
 */

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

const clipPath = (clip) =>
  `${API_BASE}/audio-foundry/voice-clips/${encodeURIComponent(clip?.filename || clip?.id || "")}`;

/** The clips that are saved voices: only a clip with consent recorded is one. */
export const savedVoicesOf = (clips) => (clips || []).filter((clip) => clip.consented);

/**
 * Save a recording or an imported file as a voice. Sent only after the person
 * confirmed the consent statement; the backend writes the consent record.
 * `source` is "recorded" or "imported".
 */
export const saveVoice = async ({ file, name, source }) => {
  const form = new FormData();
  form.append("file", file, file.name || "voice.wav");
  form.append("name", name);
  form.append("source", source);
  form.append("consent_confirmed", "true");
  const response = await axios.post(`${API_BASE}/audio-foundry/voice-clips/upload`, form, {
    headers: { "Content-Type": "multipart/form-data" },
  });
  return response.data;
};

/** Change the name a voice is listed under; its id stays the same. */
export const renameVoice = async (clip, name) => {
  const response = await axios.patch(clipPath(clip), { name });
  return response.data;
};

/** `{voice, label, stored}`: the voice spoken with when a caller names none. */
export const getSystemVoice = async () => {
  const response = await axios.get(`${API_BASE}/audio-foundry/system-voice`);
  return response.data;
};

/** Choose the system voice; an empty id clears it. */
export const setSystemVoice = async (voiceId) => {
  const response = await axios.post(`${API_BASE}/audio-foundry/system-voice`, { voice: voiceId || "" });
  return response.data;
};

/** The saved voice that is `language`'s default, or undefined. */
export const languageDefaultOf = (clips, language) =>
  savedVoicesOf(clips).find((clip) => (clip.default_for || []).includes(language));

/**
 * Make a saved voice the default for a language (`isDefault` false: stop it
 * being that). A language has one default, so this takes it from the voice
 * that had it. Returns `{defaults: {language: voice id}}`.
 */
export const setLanguageDefault = async (clip, language, isDefault) => {
  const response = await axios.post(`${clipPath(clip)}/language-default`, { language, default: isDefault });
  return response.data;
};
