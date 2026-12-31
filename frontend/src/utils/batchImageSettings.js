// Pure helpers for the Batch Image Generator page: model-family detection,
// per-family quality presets, and the prompt list that is actually submitted.
//
// Kept out of the page component so the Preview dialog and startGeneration
// share one prompt builder (they used to disagree about Look & Feel) and so
// the family logic has a single definition instead of four inline tests that
// disagreed about `auto` and exact-vs-fuzzy matching.
import { translate } from "../i18n";

/**
 * Sampling family for a catalog model id. `auto` is its own family, used only
 * while the page does not know what Auto renders with (controlsModelFor): it
 * mirrors Z-Image's presets with guidance left editable.
 */
export function modelFamily(model) {
  const m = String(model || 'auto').toLowerCase();
  if (m === 'auto') return 'auto';
  // Shipped `qwen-image-21` and user `user-qwen-image-21-<slug>`. Tested before
  // the substring families so a slug cannot pull the id elsewhere; the editing
  // model `qwen-image-edit` does not contain this token and is unaffected.
  if (m.includes('qwen-image-21')) return 'qwen-image-21';
  // Shipped `moss-image` and user `user-moss-image-<slug>`; tested before FLUX
  // because a MOSS repack can carry the FLUX.2 VAE's name.
  if (m.includes('moss-image')) return 'moss-image';
  // Ideogram 4; tested before FLUX because its repo carries the FLUX.2 VAE.
  if (m.includes('ideogram4')) return 'ideogram4';
  // MiniMax H3 stills (one frame from the H3 video model).
  if (m.includes('minimax-h3-t2i')) return 'minimax-h3-t2i';
  // FLUX 3 Image Klein; its ids also contain 'flux', so it is tested first.
  if (m.includes('flux3')) return 'flux3-klein';
  if (m.includes('flux')) return 'flux';
  if (m.includes('zimage') || m.includes('z-image')) return 'zimage';
  // Raw only when "raw" is a whole id segment (krea2-raw), not part of a word
  // in a user model's name ("drawing"); stills_defaults.is_krea2_raw matches.
  if (m.includes('krea')) return /(^|[^a-z0-9])raw($|[^a-z0-9])/.test(m) ? 'krea-raw' : 'krea-turbo';
  if (m.includes('sana')) return 'sana';
  if (m.includes('xl')) return m.includes('turbo') ? 'sdxl-turbo' : 'sdxl';
  return 'sd';
}

/**
 * The family a user LoRA must name in `applies_to` (adapter rows of
 * /batch-image/models) to stack on a render with this model, or null when the
 * page offers no LoRAs for it.
 *
 * `auto` is read through `autoModel`, the model /batch-image/models says Auto
 * renders with on this machine (the Settings choice, else the per-card router),
 * whatever its family. A request on Auto with LoRAs is checked against that
 * model and every prompt in it renders with it, on ComfyUI for SDXL, FLUX and
 * MOSS-Image, offline for Z-Image and Krea 2
 * (batch_image_generation_api._lora_check_model). With no autoModel the backend
 * refuses LoRAs on Auto, so none are offered.
 */
export function loraFamilyFor(model, autoModel = null) {
  const toLora = (fam) => (fam.startsWith('krea') ? 'krea2' : fam.replace('-turbo', ''));
  const fam = modelFamily(model);
  if (fam !== 'auto') return toLora(fam);
  const autoFam = autoModel ? modelFamily(autoModel) : 'auto';
  return autoFam === 'auto' ? null : toLora(autoFam);
}

/** Z-Image proper (CFG-distilled). `auto` is deliberately NOT included. */
export const isZimageModel = (model) => modelFamily(model) === 'zimage';

/**
 * Stills paths with no negative prompt: Z-Image and Krea 2 Turbo (CFG-free)
 * and Sana Sprint (its pipeline takes none). Krea Raw still uses one; `auto`
 * may route to SDXL so it stays editable. Whether anatomy phrasing applies is
 * a different question, answered by promptStyleFor: the backend skips it for
 * prose models only, and Krea Turbo and Sana still take it.
 */
export function ignoresNegativeAndAnatomy(model) {
  const fam = modelFamily(model);
  return fam === 'zimage' || fam === 'krea-turbo' || fam === 'sana';
}

/**
 * How the model reads a prompt: 'natural' (an LLM text encoder trained on
 * prose; Z-Image) or 'tags' (CLIP-era models that take comma tags). The backend
 * skips the content-type and anatomy tag stuffing for natural models, so the
 * page hides those controls for them. The answer comes from /batch-image/models
 * (`prompt_style` per row, `auto_prompt_style` for Auto); the family table is
 * the fallback for the first paint, before the list has arrived.
 */
export function promptStyleFor(model, modelOptions = [], autoPromptStyle = null) {
  const m = String(model || 'auto');
  if (m === 'auto') return autoPromptStyle || 'natural';
  const opt = (modelOptions || []).find((o) => o.value === m);
  if (opt?.promptStyle) return opt.promptStyle;
  const fam = modelFamily(m);
  return ['zimage', 'qwen-image-21', 'moss-image', 'flux3-klein', 'ideogram4', 'minimax-h3-t2i'].includes(fam) ? 'natural' : 'tags';
}

// Qwen-Image 2.1 guidance range. The official ComfyUI template
// (image_qwen_image_2_1_t2i.json) runs cfg 1.0 and says to raise it only with a
// negative prompt. The slider stops at 5, the upper end of the registry's
// cfg_range for qwen-image-21 (media_model_registry.IMAGE_MODEL_LIMITS):
// compared at 1024x1024 with a negative prompt, cfg 3 and 5 render clean and
// cfg 9 crushes the shadows to black.
export const QWEN_IMAGE_21_GUIDANCE_MAX = 5;

// MOSS-Image guidance range: the official ComfyUI template runs 2.5, the
// model's user guide 3.0-6.0. The slider stops at 6, the upper end of the
// registry's cfg_range for moss-image (media_model_registry.IMAGE_MODEL_LIMITS):
// compared at 1024x1024, 2.5 to 6 all render clean.
export const MOSS_IMAGE_GUIDANCE_MAX = 6;

// Ideogram 4 guidance range: the official template runs DualModelGuider at 7.
// The slider stops at 9, the upper end of the registry's cfg_range for
// ideogram4 (media_model_registry.IMAGE_MODEL_LIMITS); a typed value still wins.
export const IDEOGRAM4_GUIDANCE_MAX = 9;

// FLUX 3 Image Klein is step-distilled: the official template samples at cfg 1
// and the ComfyUI docs say raising it does not help, so guidance is fixed.
export const FLUX3_KLEIN_GUIDANCE = 1.0;

// MiniMax H3 stills sample with no CFG (BasicGuider in the official template),
// so guidance is fixed.
export const H3_STILL_GUIDANCE = 0;

export const ZIMAGE_STEPS = 9;
export const ZIMAGE_GUIDANCE = 0;

// Steps each Z-Image preset legitimately uses, so the guard in the page corrects
// foreign values without fighting the model's own Fast / Standard / High-2K presets.
export const ZIMAGE_PRESET_STEPS = { fast: 6, standard: 9, 'high-2k': 9 };

const ZIMAGE_PRESETS = [
  { value: 'fast', get label() { return translate('options.imagePresets.labels.fast'); }, steps: 6, guidance: 0.0, get description() { return translate('options.imagePresets.descriptions.zimage.fast'); } },
  { value: 'standard', get label() { return translate('options.imagePresets.labels.standard'); }, steps: 9, guidance: 0.0, get description() { return translate('options.imagePresets.descriptions.zimage.standard'); } },
  // The 2K jump is its own explicitly-labelled preset: a preset that silently
  // rewrote the canvas to 2048x2048 put 16GB cards into memory crashes.
  { value: 'high-2k', get label() { return translate('options.imagePresets.labels.high2k'); }, steps: 9, guidance: 0.0, get description() { return translate('options.imagePresets.descriptions.zimage.high2k'); } },
];

const PRESETS_BY_FAMILY = {
  flux: [
    { value: 'flux-fast', get label() { return translate('options.imagePresets.labels.fluxFast'); }, steps: 16, guidance: 3.0, get description() { return translate('options.imagePresets.descriptions.flux.fluxFast'); } },
    { value: 'flux-quality', get label() { return translate('options.imagePresets.labels.fluxQuality'); }, steps: 28, guidance: 3.5, get description() { return translate('options.imagePresets.descriptions.flux.fluxQuality'); } },
    { value: 'flux-ultra', get label() { return translate('options.imagePresets.labels.fluxUltra'); }, steps: 40, guidance: 4.0, get description() { return translate('options.imagePresets.descriptions.flux.fluxUltra'); } },
  ],
  zimage: ZIMAGE_PRESETS,
  // Auto before /batch-image/models has named its model (controlsModelFor):
  // the product default is Z-Image, so its presets mirror that family.
  auto: ZIMAGE_PRESETS,
  'krea-turbo': [
    { value: 'fast', get label() { return translate('options.imagePresets.labels.fast'); }, steps: 6, guidance: 0.0, get description() { return translate('options.imagePresets.descriptions.kreaTurbo.fast'); } },
    { value: 'standard', get label() { return translate('options.imagePresets.labels.standard'); }, steps: 8, guidance: 0.0, get description() { return translate('options.imagePresets.descriptions.kreaTurbo.standard'); } },
    { value: 'high', get label() { return translate('options.imagePresets.labels.high'); }, steps: 12, guidance: 0.0, get description() { return translate('options.imagePresets.descriptions.kreaTurbo.high'); } },
  ],
  'krea-raw': [
    { value: 'standard', get label() { return translate('options.imagePresets.labels.standard'); }, steps: 40, guidance: 3.5, get description() { return translate('options.imagePresets.descriptions.kreaRaw.standard'); } },
    { value: 'high', get label() { return translate('options.imagePresets.labels.high'); }, steps: 52, guidance: 3.5, get description() { return translate('options.imagePresets.descriptions.kreaRaw.high'); } },
    { value: 'ultra', get label() { return translate('options.imagePresets.labels.ultra'); }, steps: 60, guidance: 3.5, get description() { return translate('options.imagePresets.descriptions.kreaRaw.ultra'); } },
  ],
  // SDXL Turbo is a 1-4 step, CFG-free distillation; the backend validator
  // clamps to that range (settings_validator.py), so offering the SDXL Base
  // 20-35 step presets showed numbers that never ran.
  'sdxl-turbo': [
    { value: 'fast', get label() { return translate('options.imagePresets.labels.fast'); }, steps: 1, guidance: 0.0, get description() { return translate('options.imagePresets.descriptions.sdxlTurbo.fast'); } },
    { value: 'standard', get label() { return translate('options.imagePresets.labels.standard'); }, steps: 4, guidance: 0.0, get description() { return translate('options.imagePresets.descriptions.sdxlTurbo.standard'); } },
  ],
  // Sana Sprint samples in 1-4 steps with an embedded guidance of 4.5; 2 steps
  // was the cleanest of 1/2/4 (media_model_registry, sana family row).
  sana: [
    { value: 'fast', get label() { return translate('options.imagePresets.labels.fast'); }, steps: 1, guidance: 4.5, get description() { return translate('options.imagePresets.descriptions.sana.fast'); } },
    { value: 'standard', get label() { return translate('options.imagePresets.labels.standard'); }, steps: 2, guidance: 4.5, get description() { return translate('options.imagePresets.descriptions.sana.standard'); } },
  ],
  // Qwen-Image 2.1 numbers come from the official ComfyUI template
  // (image_qwen_image_2_1_t2i.json): 25 steps, cfg 1.0, euler/simple, with the
  // note that the official pipeline uses 40-50 steps. Nothing below 25 is offered
  // because no faster count has been measured on a card.
  'qwen-image-21': [
    { value: 'standard', get label() { return translate('options.imagePresets.labels.standard'); }, steps: 25, guidance: 1.0, get description() { return translate('options.imagePresets.descriptions.qwenImage21.standard'); } },
    { value: 'high', get label() { return translate('options.imagePresets.labels.high'); }, steps: 40, guidance: 1.0, get description() { return translate('options.imagePresets.descriptions.qwenImage21.high'); } },
  ],
  // MOSS-Image numbers come from the official ComfyUI template
  // (image_moss_image_t2i.json: 25 steps, cfg 2.5, er_sde/simple) and the
  // model's user guide (50 steps, cfg 3.0). Fast is 16 steps: compared from 12
  // to 50 at 1024x1024, 16 renders lettering and figures as clean as 25
  // (media_model_registry, moss-image row).
  'moss-image': [
    { value: 'fast', get label() { return translate('options.imagePresets.labels.fast'); }, steps: 16, guidance: 2.5, get description() { return translate('options.imagePresets.descriptions.mossImage.fast'); } },
    { value: 'standard', get label() { return translate('options.imagePresets.labels.standard'); }, steps: 25, guidance: 2.5, get description() { return translate('options.imagePresets.descriptions.mossImage.standard'); } },
    { value: 'high', get label() { return translate('options.imagePresets.labels.high'); }, steps: 50, guidance: 3.0, get description() { return translate('options.imagePresets.descriptions.mossImage.high'); } },
  ],
  // Ideogram 4 numbers are the official ComfyUI template's three presets
  // (image_ideogram4_t2i_int8.json: Turbo 12, Default 20, Quality 48 steps,
  // DualModelGuider cfg 7); the scheduler's mu/std follow the step count.
  ideogram4: [
    { value: 'fast', get label() { return translate('options.imagePresets.labels.fast'); }, steps: 12, guidance: 7.0, get description() { return translate('options.imagePresets.descriptions.ideogram4.fast'); } },
    { value: 'standard', get label() { return translate('options.imagePresets.labels.standard'); }, steps: 20, guidance: 7.0, get description() { return translate('options.imagePresets.descriptions.ideogram4.standard'); } },
    { value: 'high', get label() { return translate('options.imagePresets.labels.high'); }, steps: 48, guidance: 7.0, get description() { return translate('options.imagePresets.descriptions.ideogram4.high'); } },
  ],
  // FLUX 3 Image Klein numbers come from the official ComfyUI template
  // (image_flux3_klein_distilled_t2i.json: 15 steps, cfg 1, er_sde/simple).
  // MiniMax H3 stills: the official template's 30 steps, no CFG
  // (video_model_registry minimax-h3-t2i, where the measurements are).
  'minimax-h3-t2i': [
    { value: 'standard', get label() { return translate('options.imagePresets.labels.standard'); }, steps: 30, guidance: 0, get description() { return translate('options.imagePresets.descriptions.h3Still.standard'); } },
  ],
  'flux3-klein': [
    { value: 'standard', get label() { return translate('options.imagePresets.labels.standard'); }, steps: 15, guidance: 1.0, get description() { return translate('options.imagePresets.descriptions.flux3Klein.standard'); } },
  ],
  sdxl: [
    { value: 'fast', get label() { return translate('options.imagePresets.labels.fast'); }, steps: 20, guidance: 6.0, get description() { return translate('options.imagePresets.descriptions.sdxl.fast'); } },
    { value: 'standard', get label() { return translate('options.imagePresets.labels.standard'); }, steps: 25, guidance: 7.0, get description() { return translate('options.imagePresets.descriptions.sdxl.standard'); } },
    { value: 'high', get label() { return translate('options.imagePresets.labels.high'); }, steps: 35, guidance: 7.5, get description() { return translate('options.imagePresets.descriptions.sdxl.high'); } },
  ],
  sd: [
    { value: 'fast', get label() { return translate('options.imagePresets.labels.fast'); }, steps: 15, guidance: 7.0, get description() { return translate('options.imagePresets.descriptions.sd.fast'); } },
    { value: 'standard', get label() { return translate('options.imagePresets.labels.standard'); }, steps: 20, guidance: 7.5, get description() { return translate('options.imagePresets.descriptions.sd.standard'); } },
    { value: 'high', get label() { return translate('options.imagePresets.labels.high'); }, steps: 30, guidance: 8.0, get description() { return translate('options.imagePresets.descriptions.sd.high'); } },
  ],
};

/** Quality presets offered for a model. */
export function qualityPresetsForModel(model) {
  return PRESETS_BY_FAMILY[modelFamily(model)] || PRESETS_BY_FAMILY.sd;
}

// The preset whose steps/guidance match the family's recommended recipe.
const DEFAULT_PRESET_BY_FAMILY = {
  flux: 'flux-quality',
  zimage: 'standard',
  auto: 'standard',
  'krea-turbo': 'standard',
  'krea-raw': 'high',
  'sdxl-turbo': 'standard',
  sana: 'standard',
  'qwen-image-21': 'standard',
  'moss-image': 'standard',
  'flux3-klein': 'standard',
  ideogram4: 'standard',
  'minimax-h3-t2i': 'standard',
  sdxl: 'standard',
  sd: 'standard',
};

/**
 * Preset to select after switching to `model`. Keeps `current` when the new
 * family offers it; otherwise the family default. Without this a value from
 * another family (e.g. 'flux-quality' after leaving FLUX) sat on the Select as
 * an out-of-range value and the "Quality" chip described settings not in use.
 */
export function resolveQualityPreset(model, current) {
  const presets = qualityPresetsForModel(model);
  if (current && presets.some((p) => p.value === current)) return current;
  return DEFAULT_PRESET_BY_FAMILY[modelFamily(model)] || 'standard';
}

/** Families whose stills render on a ComfyUI graph, one picture at a time. */
export const COMFY_STILLS_FAMILIES = new Set(['flux', 'qwen-image-21', 'moss-image', 'flux3-klein', 'ideogram4', 'minimax-h3-t2i']);

/** The page's Max Workers where no family renders one picture at a time. */
export const DEFAULT_MAX_WORKERS = 2;

/**
 * The model whose family sets the page's quality presets, steps, guidance,
 * sizes and family notes: the picked model, or on Auto the model Auto renders
 * with (`samplingModel`, the page's copy of /batch-image/models' auto_model).
 * `auto`, with its own table, only while that is not known.
 */
export function controlsModelFor(model, samplingModel) {
  const m = String(model || 'auto');
  if (m !== 'auto') return m;
  const s = String(samplingModel || '');
  return s && s !== 'auto' ? s : 'auto';
}

/**
 * `prev` with `model` selected and the sampling controls set for
 * `samplingModel`, the model that render uses (the model itself, or what Auto
 * renders with). The preset is kept where that family offers it, else the
 * family default, and steps and guidance take the preset's values.
 *
 * `followAuto` is for Auto moving to another model with no pick on this page
 * (a Settings > Generation choice, an install, settings saved on another day).
 * A typed step count stays, as the backend keeps it, and so does a size
 * `sizeOffered(width, height, samplingModel)` says the new family offers. A
 * pick resets both.
 */
export function paramsForModel(prev, model, samplingModel, { followAuto = false, sizeOffered = null } = {}) {
  const auto = String(model || 'auto') === 'auto';
  const sampling = auto ? controlsModelFor('auto', samplingModel) : model;
  const fam = modelFamily(sampling);
  const next = { ...prev, model, sampling_model: auto && sampling !== 'auto' ? sampling : null };
  const presetValue = resolveQualityPreset(sampling, prev.quality_preset);
  const preset = qualityPresetsForModel(sampling).find((p) => p.value === presetValue);
  const keepSteps = followAuto && prev.steps_explicit === true;
  next.quality_preset = presetValue;
  if (!keepSteps) {
    next.steps_explicit = false;
    if (preset) next.steps = preset.steps;
  }
  if (preset) next.guidance = preset.guidance;
  if (fam === 'zimage') {
    // Z-Image is CFG-free: guidance MUST be 0, official recipe is 9 steps.
    if (!keepSteps) next.steps = ZIMAGE_PRESET_STEPS[presetValue] ?? ZIMAGE_STEPS;
    next.guidance = ZIMAGE_GUIDANCE;
  }
  if (fam === 'flux3-klein') next.guidance = FLUX3_KLEIN_GUIDANCE;
  if (fam === 'minimax-h3-t2i') next.guidance = H3_STILL_GUIDANCE;
  // VRAM safety: a ComfyUI graph renders one picture at a time. The slider is
  // locked there, so a 1 left from such a family was never picked: leaving it
  // restores the default.
  const prevFam = modelFamily(controlsModelFor(prev.model, prev.sampling_model));
  if (COMFY_STILLS_FAMILIES.has(fam)) next.max_workers = 1;
  else if (COMFY_STILLS_FAMILIES.has(prevFam) && prev.max_workers === 1) next.max_workers = DEFAULT_MAX_WORKERS;

  // SD 1.5-class finetunes are 512-native; every other family starts at 1024.
  const familySide = fam === 'sd' ? 512 : 1024;
  const keepSize = followAuto && (!sizeOffered || sizeOffered(prev.width, prev.height, sampling));
  if (!keepSize) {
    next.width = familySide;
    next.height = familySide;
  }
  // The explicit High 2K preset is the only thing that puts the canvas at
  // 2048x2048, and leaving it restores 1K (a 2K draft is the 16 GB OOM the
  // preset was split out to avoid).
  if (presetValue === 'high-2k' && !followAuto) {
    next.width = 2048;
    next.height = 2048;
  } else if (presetValue !== 'high-2k' && prev.quality_preset === 'high-2k'
    && next.width === 2048 && next.height === 2048) {
    next.width = familySide;
    next.height = familySide;
  }
  return next;
}

/**
 * `prev` with its sampling controls set for the model that renders, or `prev`
 * itself when they already are. On Auto that is `autoModel` (null when the
 * model list could not name one: `auto`'s own table); before the list has
 * answered (`listed` false) the Auto model the page last saw stands. A preset
 * the family does not offer (restored from another family) is replaced too.
 */
export function syncSamplingControls(prev, autoModel, { listed = true, sizeOffered = null } = {}) {
  const auto = String(prev.model || 'auto') === 'auto';
  const current = controlsModelFor(prev.model, prev.sampling_model);
  const target = !auto ? prev.model : listed ? controlsModelFor('auto', autoModel) : current;
  const offered = qualityPresetsForModel(target).some((p) => p.value === prev.quality_preset);
  if (modelFamily(current) === modelFamily(target) && offered) {
    const want = auto && target !== 'auto' ? target : null;
    return (prev.sampling_model ?? null) === want ? prev : { ...prev, sampling_model: want };
  }
  return paramsForModel(prev, prev.model, target, { followAuto: true, sizeOffered });
}

/**
 * What a batch's sampling notices say, each once: steps raised to a model's
 * measured floor, or Auto's steps and guidance resampled for the model it
 * rendered with. From the status route's steps_notices, else each result's.
 */
export function batchStepsNotices(batch) {
  const listed = Array.isArray(batch?.steps_notices)
    ? batch.steps_notices
    : (batch?.results || []).map((r) => r?.metadata?.steps_notice);
  return [...new Set(listed.filter((n) => typeof n === 'string' && n.trim()).map((n) => n.trim()))];
}

/**
 * The steps one image rendered at and the count that was asked for, when the
 * two differ (a floor or an Auto resample changed it), else null.
 */
export function stepsChangeOf(metadata) {
  const steps = Number(metadata?.steps);
  const requested = metadata?.steps_requested;
  if (requested === null || requested === undefined || requested === '') return null;
  const asked = Number(requested);
  if (!Number.isFinite(steps) || !Number.isFinite(asked) || steps === asked) return null;
  return { steps, requested: asked };
}

/**
 * What the backend changed in a batch's sampling, from its images' metadata,
 * for the queue card and the batch window to say in the reader's language:
 * `changes` holds one { model, steps, guidance } per distinct change, where
 * `model` is the model the image names (null when it names none or Auto),
 * `steps` is stepsChangeOf's { steps, requested } and `guidance` is
 * { guidance, requested } for an image with a notice whose guidance differs
 * from what a typed-prompt batch sent (retry_data). `unexplained` keeps the
 * backend's own sentences for notices those fields do not account for (a
 * status without results, a guidance-only change the batch cannot show), so
 * nothing the backend said is dropped.
 */
export function batchSamplingChanges(batch) {
  const results = Array.isArray(batch?.results) ? batch.results : [];
  if (!results.length) return { changes: [], unexplained: batchStepsNotices(batch) };
  const sent = batch?.retry_data?.mode === 'text' ? Number(batch.retry_data?.params?.guidance) : NaN;
  const changes = new Map();
  const unexplained = new Set();
  results.forEach((r) => {
    const md = r?.metadata;
    if (!md) return;
    const notice = typeof md.steps_notice === 'string' ? md.steps_notice.trim() : '';
    const steps = stepsChangeOf(md);
    const rendered = Number(md.guidance);
    const guidance = notice && Number.isFinite(sent) && Number.isFinite(rendered) && Math.abs(rendered - sent) > 1e-6
      ? { guidance: rendered, requested: sent }
      : null;
    // 'auto' names no model: a prompt the router placed records Auto itself.
    const used = typeof md.model_used === 'string' ? md.model_used.trim() : '';
    const model = used && used.toLowerCase() !== 'auto' ? used : null;
    if (!steps && !guidance) {
      if (notice) unexplained.add(notice);
      return;
    }
    const key = JSON.stringify([model, steps, guidance]);
    if (!changes.has(key)) changes.set(key, { model, steps, guidance });
  });
  return { changes: [...changes.values()], unexplained: [...unexplained] };
}

// Legacy batches stored prompts with the old " (i+1)" copy counter baked in.
// Strip it when rehydrating so re-runs don't compound the marker.
// Mirrors _TRAILING_COUNTER in backend/services/image_prompt_sanitize.py.
export const stripCopyCounter = (p) =>
  String(p ?? '').replace(/(?:\s*\(\d{1,3}\))+\s*$/, '').trim() || String(p ?? '');

/** Highest quantity the page accepts; the backend caps the prompt list to match. */
export const MAX_QUANTITY = 100;

/** Largest image seed: the 2**32 space the backend draws image seeds from. */
export const IMAGE_MAX_SEED = 2 ** 32 - 1;

/** The Seed box's text as a seed, or null for a new seed per image. */
export const parseImageSeed = (text) => {
  const t = String(text ?? '').trim();
  if (!/^\d+$/.test(t)) return null;
  const n = Number(t);
  return n <= IMAGE_MAX_SEED ? n : null;
};

export function clampQuantity(value) {
  const n = parseInt(value, 10);
  if (!Number.isFinite(n) || n < 1) return 1;
  return Math.min(n, MAX_QUANTITY);
}

/**
 * The exact prompt list that will be submitted for single/bulk mode.
 *
 * - single: the whole textarea is ONE prompt (line breaks preserved).
 * - bulk: one prompt per non-empty line.
 * Look & Feel, when set, is appended to every prompt as ", <look>". Quantity
 * repeats each prompt verbatim; the backend keys images by position, so no
 * copy counter is added to the text.
 */
export function buildFinalPrompts({ inputMode, batchItems, lookAndFeel, quantity }) {
  const look = String(lookAndFeel || '').trim();
  const withLook = (p) => (look ? `${p}, ${look}` : p);

  let base;
  if (inputMode === 'single') {
    const single = String(batchItems || '').trim();
    base = single ? [single] : [];
  } else {
    base = String(batchItems || '')
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean);
  }

  const copies = clampQuantity(quantity);
  const out = [];
  base.forEach((p) => {
    const finalPrompt = withLook(p);
    for (let i = 0; i < copies; i++) out.push(finalPrompt);
  });
  return out;
}

/**
 * Picker option for one row of /batch-image/models. A model that is not on
 * disk says so: it installs from Install (Manage models), never from Generate.
 */
export function imageModelOption(m) {
  const installed = m.is_downloaded !== false;
  return {
    value: m.id,
    label: m.recommended ? `${m.label} ⭐` : m.label,
    description: installed
      ? (m.description || '')
      : (m.size_gb
        ? translate('messages.imageModels.notInstalledSize', { description: m.description || '', size: m.size_gb })
        : translate('messages.imageModels.notInstalled', { description: m.description || '' })).trim(),
    installed,
    recommended: !!m.recommended,
    name: m.name || m.label || m.id,
    sizeGb: m.size_gb || 0,
    // False when this machine's RAM cannot take a render on it; under WSL,
    // wslMemoryGb is the memory= it would start under, and appMemoryGb what the
    // Windows app's memory menu can give (0 without that menu).
    fitsRam: m.fits_ram !== false,
    ramGb: m.ram_gb || 0,
    wslMemoryGb: m.wsl_memory_gb || 0,
    appMemoryGb: m.app_memory_gb || 0,
    promptStyle: m.prompt_style || null,
  };
}

/**
 * What Generate is waiting on for `value`, or null when nothing is.
 *
 * A picked model that is not installed blocks Generate: the run would be
 * refused. Auto chooses among installed models, so it never blocks; when no
 * listed model is installed it names the recommended one so the page can
 * offer Install (a ComfyUI route may still render without it). The list API
 * moves `recommended` to a model that can run here when the catalog's choice
 * can't, and to the one that needs the least RAM when none can (`fitsRam` false).
 */
export function modelInstallNeed(options, value) {
  if (!value || value === 'auto') {
    const listed = options.filter((o) => o.value !== 'auto');
    if (listed.length === 0 || listed.some((o) => o.installed)) return null;
    return { option: listed.find((o) => o.recommended) || listed[0], blocks: false };
  }
  const option = options.find((o) => o.value === value);
  return option && option.installed === false ? { option, blocks: true } : null;
}
