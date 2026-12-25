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
 * What a lip-sync clip renders with. The talking model draws it, so its own
 * speed profiles apply, not those of the model picked on the page. Without a
 * choice it is Lightning when that LoRA is installed, as the server decides.
 *
 * @param {object} args
 * @param {Array<object>} [args.rows]  rows of GET /batch-video/models
 * @param {string} args.modelId        the talking model
 * @param {string} [args.speed]        the profile picked, "" for none
 * @param {string|number} [args.steps] a step count typed for the standard profile
 * @returns {{options: Array<{key: string, label: string, installed: boolean}>, speed: string, steps: number|null, typed: boolean, label: string}}
 */
export function lipSyncSpeed({ rows = [], modelId, speed = "", steps = "" }) {
  const caps = rows.find((m) => m.id === modelId)?.capabilities || {};
  const options = Object.entries(caps.speed_profiles || {}).map(([key, spec]) => ({
    key,
    label: spec.label || key,
    installed: !spec.lora || Boolean(rows.find((m) => m.id === spec.lora)?.is_ready),
  }));
  const picked = options.find((o) => o.key === speed && o.installed)
    || options.find((o) => o.key !== "standard" && o.installed)
    || options.find((o) => o.key === "standard");
  const typedSteps = picked?.key === "standard" ? parseInt(steps, 10) : NaN;
  const typed = Number.isFinite(typedSteps) && typedSteps > 0;
  const count = typed ? typedSteps : caps.speed_profiles?.[picked?.key]?.steps || caps.default_steps || null;
  return {
    options,
    speed: picked?.key || "",
    steps: count,
    typed,
    label: typed ? picked.label.replace(/\d+/, String(count)) : picked?.label || "",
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
