// The voices as the voice pickers read them (GET /api/audio-foundry/voices): the
// Kokoro catalog and the person's saved (cloned) voices, and what a stored voice
// id means when Film Crew renders a character's lines.
//
// A render sends a catalog voice or a saved voice to Audio Foundry and leaves
// out anything else (backend/services/swarm/clients.py, _foundry_voice): an
// empty id or "default" means Audio Foundry's automatic voice, and an id that is
// neither is dropped, so the automatic voice speaks instead. That includes a
// saved voice whose clip was deleted or whose consent was withdrawn.

const SAVED_PREFIX = "clone:";

/** True when `id` has the shape of a saved voice id (`clone:<clip file>`). */
export const isSavedVoiceId = (id) =>
  typeof id === "string" && id.startsWith(SAVED_PREFIX) && id.length > SAVED_PREFIX.length;

/** The saved voices of a /voices answer as `[{id, label, clip, ...}]`; empty when it has none. */
export function savedVoices(data) {
  return Array.isArray(data?.saved) ? data.saved.filter((voice) => isSavedVoiceId(voice?.id)) : [];
}

/** The catalog's groups from a /voices answer, or null when it has none. */
export function catalogGroups(data) {
  const groups = data?.kokoro?.groups;
  return Array.isArray(groups) && groups.length > 0 ? groups : null;
}

/**
 * Map of voice id to `{id, label, group, installed}`, or null without groups.
 * A voice in a language that is not installed also carries `language` and
 * `install`, the Manage-models row `{id, name}` that installs it. Each of
 * `saved` (see savedVoices) is added as `{id, label, clip, saved: true}`.
 */
export function indexVoices(groups, saved = []) {
  if (!groups) return null;
  const index = new Map();
  saved.forEach((voice) => index.set(voice.id, { ...voice, saved: true }));
  groups.forEach((group) => {
    (group.voices || []).forEach((voice) => {
      index.set(voice.id, {
        ...voice,
        group: group.label,
        language: group.language,
        install: group.install || null,
      });
    });
  });
  return index;
}

/** True when the voice's language still has to be installed (Japanese, Mandarin). */
export const needsLanguage = (voice) => voice?.language_installed === false;

/**
 * What `voiceId` means for a render, given the catalog `index`:
 *   default        nothing set ("" or "default"): Audio Foundry's automatic voice
 *   installed      a catalog voice whose voice pack is on this machine
 *   not_installed  a catalog voice whose pack is not installed yet (Audio
 *                  Studio → Manage models); Audio Foundry refuses it until then
 *   language_not_installed  a catalog voice whose language is its own Install
 *                  in Manage models and is not installed; refused until then
 *   saved          one of the person's saved voices; Chatterbox clones it
 *   saved_gone     a saved voice id that is not saved any more (clip deleted or
 *                  consent withdrawn); renders drop it and use the automatic voice
 *   invalid        not a catalog voice; renders drop it and use the automatic voice
 *   unknown        the catalog could not be loaded, so nothing is claimed
 * A voice without an `installed` flag (an older plugin) counts as installed.
 */
export function voiceStatus(voiceId, index) {
  const id = (voiceId || "").trim();
  if (!id || id === "default") return { state: "default", id: "" };
  if (!index) return { state: "unknown", id };
  const voice = index.get(id);
  if (!voice) return { state: isSavedVoiceId(id) ? "saved_gone" : "invalid", id };
  if (voice.saved) return { state: "saved", id, voice };
  if (needsLanguage(voice)) return { state: "language_not_installed", id, voice };
  return { state: voice.installed === false ? "not_installed" : "installed", id, voice };
}
