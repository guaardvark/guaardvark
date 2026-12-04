/**
 * Voice settings: one set of defaults and one reader/writer.
 *
 * The voice session (global mic), Settings → Voice and the Voice page all read
 * from here, so a default cannot differ between the screen that shows it and
 * the code that uses it. Values persist in localStorage under
 * VOICE_SETTINGS_KEY; writers announce changes with VOICE_SETTINGS_EVENT
 * because the browser's storage event only reaches other tabs.
 */

import { translate } from "../i18n";

export const VOICE_SETTINGS_KEY = "guaardvark_voiceSettings";
export const VOICE_SETTINGS_EVENT = "voiceSettingsChanged";

/** What a click on a mic button does. Holding a mic button always talks. */
export const ACTIVATION_MODES = Object.freeze(["push", "toggle", "handsfree"]);
export const DEFAULT_ACTIVATION_MODE = "handsfree";
// Getters, so each read follows the interface's language.
export const ACTIVATION_MODE_LABELS = Object.freeze({
  get push() { return translate("options.voiceActivation.push.label"); },
  get toggle() { return translate("options.voiceActivation.toggle.label"); },
  get handsfree() { return translate("options.voiceActivation.handsfree.label"); },
});
export const ACTIVATION_MODE_HELP = Object.freeze({
  get push() { return translate("options.voiceActivation.push.help"); },
  get toggle() { return translate("options.voiceActivation.toggle.help"); },
  get handsfree() { return translate("options.voiceActivation.handsfree.help"); },
});

/**
 * Defaults for every voice setting.
 *
 * silenceThreshold is the RMS level (0-1) the vad-processor worklet reports.
 * 0.03 sits between the two values in use before (0.02 in the listener code,
 * 0.05 in Settings); it has not been measured against a live microphone, so
 * the Voice page meter draws the line for setting it by ear. silenceTimeout
 * and maxSegmentDuration are on the Settings sliders' 500 ms / 5 s steps; a
 * shorter maximum split long requests into separate chat turns.
 */
export const VOICE_DEFAULTS = Object.freeze({
  voice: "libritts",
  ttsEnabled: true,
  micEnabled: true,
  showNarrateButtons: true,
  recordingQuality: "medium",
  recordingVolume: 1.0,
  playbackVolume: 1.0,
  playbackSpeed: 1.0,
  maxRecordingDuration: 60,
  autoGainControl: true,
  noiseSuppression: true,
  echoCancellation: true,
  silenceThreshold: 0.03,
  silenceTimeout: 1500,
  maxSegmentDuration: 30000,
  minSpeechDuration: 300,
  wakeWordEnabled: false,
  activeListeningDuration: 30000,
  bargeIn: false,
});

/** Slider bounds shared by Settings → Voice and the Voice page. */
export const VOICE_LIMITS = Object.freeze({
  silenceThreshold: { min: 0.01, max: 0.2, step: 0.01 },
  silenceTimeout: { min: 1000, max: 5000, step: 500 },
  maxSegmentDuration: { min: 10000, max: 60000, step: 5000 },
  minSpeechDuration: { min: 100, max: 2000, step: 100 },
  activeListeningDuration: { min: 10000, max: 120000, step: 5000 },
});

/**
 * A saved voice is the person's own cloned voice. Its id is `clone:<clip file>`
 * and GET /voice/voices lists it with engine "chatterbox"; it is spoken by the
 * Audio Foundry plugin and by nothing else.
 */
export const SAVED_VOICE_PREFIX = "clone:";
export const isSavedVoiceId = (id) =>
  typeof id === "string" && id.startsWith(SAVED_VOICE_PREFIX) && id.length > SAVED_VOICE_PREFIX.length;
export const isSavedVoice = (voice) => voice?.engine === "chatterbox" || isSavedVoiceId(voice?.id);

/** The clip file name inside a saved-voice id, for naming one that is no longer listed. */
export const savedVoiceClipName = (id) => (isSavedVoiceId(id) ? id.slice(SAVED_VOICE_PREFIX.length) : "");

/** /voice/voices entries split for a chooser: the saved voices, then the engine's own. */
export function groupReplyVoices(voices) {
  const list = Array.isArray(voices) ? voices : [];
  return {
    saved: list.filter(isSavedVoice),
    builtIn: list.filter((voice) => !isSavedVoice(voice)),
  };
}

/**
 * The id a reply voice has as the machine-wide system voice: its own when
 * Audio Foundry speaks it (a Kokoro or saved voice), "" for a Piper voice,
 * which cannot be the system voice.
 */
export const systemVoiceIdFor = (voice) =>
  voice && (voice.engine === "kokoro" || isSavedVoice(voice)) ? voice.id : "";

const NUMERIC_KEYS = Object.keys(VOICE_DEFAULTS).filter(
  (key) => typeof VOICE_DEFAULTS[key] === "number"
);
const BOOLEAN_KEYS = Object.keys(VOICE_DEFAULTS).filter(
  (key) => typeof VOICE_DEFAULTS[key] === "boolean"
);

function clampToLimits(key, value) {
  const limits = VOICE_LIMITS[key];
  if (!limits) return value;
  return Math.min(limits.max, Math.max(limits.min, value));
}

/**
 * Stored settings over the defaults. A stored value of the wrong type falls
 * back to its default rather than reaching the audio code.
 */
export function normalizeVoiceSettings(stored) {
  const source = stored && typeof stored === "object" ? stored : {};
  const merged = { ...VOICE_DEFAULTS, ...source };
  for (const key of NUMERIC_KEYS) {
    const n = Number(merged[key]);
    merged[key] = Number.isFinite(n) ? clampToLimits(key, n) : VOICE_DEFAULTS[key];
  }
  for (const key of BOOLEAN_KEYS) {
    if (typeof merged[key] !== "boolean") merged[key] = VOICE_DEFAULTS[key];
  }
  return merged;
}

function storageOrNull() {
  try {
    return typeof window !== "undefined" ? window.localStorage : null;
  } catch {
    return null;
  }
}

/** Current voice settings, defaults filled in. Never throws. */
export function readVoiceSettings() {
  const storage = storageOrNull();
  try {
    const raw = storage?.getItem(VOICE_SETTINGS_KEY);
    return normalizeVoiceSettings(raw ? JSON.parse(raw) : {});
  } catch {
    return normalizeVoiceSettings({});
  }
}

/** Merge `patch` into the stored settings and tell same-tab readers. */
export function updateVoiceSettings(patch) {
  const next = { ...readVoiceSettings(), ...(patch || {}) };
  const storage = storageOrNull();
  try {
    storage?.setItem(VOICE_SETTINGS_KEY, JSON.stringify(next));
  } catch {
    // Storage full or blocked: the change still applies for this page view.
  }
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(VOICE_SETTINGS_EVENT));
  }
  return normalizeVoiceSettings(next);
}

/**
 * VAD parameters for the voice session from a settings object.
 * hysteresis keeps an utterance going while the level dips below the start
 * threshold; startConfirmMs ignores single clicks and taps.
 */
export function vadConfigFrom(settings) {
  const s = normalizeVoiceSettings(settings);
  return {
    threshold: s.silenceThreshold,
    hysteresis: 0.6,
    startConfirmMs: 60,
    silenceMs: s.silenceTimeout,
    minSpeechMs: s.minSpeechDuration,
    maxSegmentMs: s.maxSegmentDuration,
  };
}

/**
 * The pause that ends an utterance while the camera is on (video chat), used
 * in place of silenceTimeout while that is still at its default; a value the
 * person set themselves is kept. 1000 ms is the Settings slider's minimum.
 * Measured 2026-12-03 on ten spoken camera questions (gemma4:12b, Piper voice):
 * all ten arrived as whole sentences at 1000 ms, and every turn answers 500 ms
 * sooner than at the 1500 ms default. Untested on speakers who pause mid-sentence.
 */
export const VIDEO_CHAT_SILENCE_MS = 1000;

/** The VAD settings for a session, with the video-chat pause when the camera is on. */
export function vadConfigForSession(settings, { videoChat = false } = {}) {
  const base = vadConfigFrom(settings);
  if (videoChat && base.silenceMs === VOICE_DEFAULTS.silenceTimeout) {
    return { ...base, silenceMs: Math.min(base.silenceMs, VIDEO_CHAT_SILENCE_MS) };
  }
  return base;
}

export const isActivationMode = (mode) => ACTIVATION_MODES.includes(mode);
