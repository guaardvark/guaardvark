// frontend/src/utils/videoSteps.js
//
// Where the step count on the Video Generator comes from, so the Steps chips
// and the Steps tile say the same thing the render does.
//
// A model that declares speed profiles (registry `capabilities.speed_profiles`)
// renders at the active profile's own step count: a turbo LoRA is trained for
// its steps, and the quality preset's number is not used. The chips are then
// disabled with that reason instead of staying live and labelling the tile.
// A step count a person typed in Advanced still wins over the profile.
import { translate } from "../i18n";

/**
 * @param {object} args
 * @param {{steps?: number, label?: string}|null} [args.profileSpec]  the active speed profile
 * @param {boolean} [args.stepsTyped]  a step count typed in Advanced
 * @returns {{fixed: boolean, steps: number|null, label: string}}
 */
export function stepsFromProfile({ profileSpec, stepsTyped = false } = {}) {
  const steps = Number(profileSpec?.steps);
  if (!profileSpec || !Number.isFinite(steps) || steps <= 0 || stepsTyped) {
    return { fixed: false, steps: null, label: "" };
  }
  const label = String(profileSpec.label || "").trim();
  // Profile labels carry the count ("Turbo (8 steps)"); add it when one does not.
  const shown = label && /\d+\s*steps?/i.test(label) ? label : translate("messages.videoSteps.profileSteps", { label: label || translate("messages.videoSteps.speedProfile"), steps });
  return { fixed: true, steps, label: shown };
}

/**
 * The LoRAs a speed profile needs that are not installed. A profile names one
 * LoRA, or a pair (Wan 14B: one per expert) that only works complete.
 *
 * @param {{lora?: string, loras?: object}|null} spec  one entry of capabilities.speed_profiles
 * @param {Array<object>} rows  rows of GET /batch-video/models
 * @returns {Array<{id: string, sizeGb: number}>}
 */
export function missingProfileLoras(spec, rows = []) {
  const needed = [spec?.lora, ...Object.values(spec?.loras || {})].filter(Boolean);
  return needed
    .map((id) => rows.find((m) => m.id === id) || { id })
    .filter((row) => !row.is_ready)
    .map((row) => ({ id: row.id, sizeGb: Number(row.install_size_gb ?? row.size_gb) || 0 }));
}

/**
 * The speed profiles of a model with their install state, and the one a render
 * uses: the wanted one when its LoRAs are installed, else the standard one.
 * Until the model list has loaded nothing is known to be missing.
 *
 * @param {object} args
 * @param {object} [args.profiles]  capabilities.speed_profiles
 * @param {string} [args.wanted]    the profile picked, or the model's starting one
 * @param {Array<object>} [args.rows]  rows of GET /batch-video/models
 * @returns {{options: Array<{key: string, label: string, installed: boolean, missing: Array<object>, sizeGb: number}>,
 *   active: string|null, blocked: object|null}}  `blocked` is the wanted option when it cannot run yet
 */
export function speedProfileChoice({ profiles, wanted, rows = [] }) {
  const options = Object.entries(profiles || {}).map(([key, spec]) => {
    const missing = rows.length ? missingProfileLoras(spec, rows) : [];
    const sizeGb = Math.round(missing.reduce((sum, m) => sum + m.sizeGb, 0) * 100) / 100;
    return { key, label: spec?.label || key, installed: !missing.length, missing, sizeGb };
  });
  const standard = options.find((o) => o.key === "standard");
  const picked = options.find((o) => o.key === wanted) || standard || options[0];
  const active = picked?.installed ? picked : standard || options.find((o) => o.installed) || picked;
  return { options, active: active?.key || null, blocked: picked && !picked.installed ? picked : null };
}

/** The sizes a lip-sync clip comes out at: film_talking_shots.clip_canvas, and the talking model's `redraw`. */
export const LIP_SYNC_SIZE = "832×480";
export const LIP_SYNC_CINEMA_SIZE = "1280×720";

/**
 * What a lip-sync clip renders with. The talking model draws it, so the page's
 * own model, size and steps do not apply. Quality is one of:
 *   quick   its fast speed profile, when that LoRA is installed
 *   full    the standard profile at its `full_render` steps, or the ones typed
 *   cinema  a full render that is then drawn again at the `redraw` size
 * Without a choice it is quick when that can run, as the server decides.
 *
 * @param {object} args
 * @param {Array<object>} [args.rows]  rows of GET /batch-video/models
 * @param {string} args.modelId        the talking model
 * @param {string} [args.speed]        the quality picked: "cinema" or a speed profile id, "" for none
 * @param {string|number} [args.steps] a step count typed for full or cinema
 * @returns {{options: Array<{key: string, quality: string, label: string, installed: boolean}>, speed: string,
 *   quality: string, profile: string, cinema: boolean, size: string, steps: number|null, explicit: boolean, label: string}}
 */
export function lipSyncSpeed({ rows = [], modelId, speed = "", steps = "" }) {
  const caps = rows.find((m) => m.id === modelId)?.capabilities || {};
  const profiles = caps.speed_profiles || {};
  const ready = (spec) => !missingProfileLoras(spec, rows).length;
  const fast = Object.keys(profiles).find((key) => key !== "standard");
  const options = [
    fast && { key: fast, quality: "quick", label: translate("videoGenerator.lipSync.quick"), installed: ready(profiles[fast]) },
    profiles.standard && { key: "standard", quality: "full", label: translate("videoGenerator.lipSync.fullQuality"), installed: true },
    profiles.standard && caps.redraw && {
      key: "cinema", quality: "cinema", label: translate("videoGenerator.lipSync.cinema"), installed: true,
    },
  ].filter(Boolean);
  const picked = options.find((o) => o.key === speed && o.installed) || options.find((o) => o.installed);
  const slow = Boolean(picked) && picked.quality !== "quick";
  const typed = slow ? parseInt(steps, 10) : NaN;
  const wanted = typed > 0 ? typed : slow ? caps.full_render?.steps : null;
  return {
    options,
    speed: picked?.key || "",
    quality: picked?.quality || "",
    profile: slow ? "standard" : picked?.key || "",
    cinema: picked?.quality === "cinema",
    size: picked?.quality === "cinema" ? LIP_SYNC_CINEMA_SIZE : LIP_SYNC_SIZE,
    steps: wanted || profiles[slow ? "standard" : picked?.key]?.steps || caps.default_steps || null,
    explicit: Boolean(wanted),
    label: picked?.label || "",
  };
}

/** Most steps a quality preset may ask for at about 1280x720 and above. */
export const HIGH_RES_MAX_STEPS = 30;

/**
 * Steps for a high-resolution render: held to HIGH_RES_MAX_STEPS, but never
 * below the fewest the model declares (CogVideoX 1.5 needs 50, and its native
 * 1360x768 is always high resolution). A typed count is kept.
 *
 * @param {object} args
 * @param {number} args.steps
 * @param {number|null} [args.minSteps]  the model's or its speed profile's declared floor
 * @param {boolean} [args.stepsTyped]  a step count typed in Advanced
 * @returns {number}
 */
export function capStepsForHighRes({ steps, minSteps = null, stepsTyped = false }) {
  if (stepsTyped) return steps;
  return Math.min(steps, Math.max(HIGH_RES_MAX_STEPS, Number(minSteps) || 0));
}

/**
 * The line under the Steps tile.
 *
 * @param {object} args
 * @param {boolean} args.lowVramClamp  Low VRAM is on AND the clamp applies to this model
 * @param {{fixed: boolean, label: string}} args.profile  from stepsFromProfile
 * @param {string} [args.presetLabel]  the selected quality chip's label
 */
export function stepsTileNote({ lowVramClamp, profile, presetLabel }) {
  if (lowVramClamp) return translate("messages.videoSteps.lowVramClamp");
  if (profile?.fixed) return translate("messages.videoSteps.setBy", { label: profile.label });
  return presetLabel || translate("messages.videoSteps.preset");
}
