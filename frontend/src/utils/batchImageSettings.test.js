import { describe, expect, it } from 'vitest';
import {
  batchSamplingChanges,
  batchStepsNotices,
  buildFinalPrompts,
  clampQuantity,
  controlsModelFor,
  ignoresNegativeAndAnatomy,
  IMAGE_MAX_SEED,
  imageModelOption,
  isZimageModel,
  loraFamilyFor,
  modelFamily,
  modelInstallNeed,
  paramsForModel,
  QWEN_IMAGE_21_GUIDANCE_MAX,
  parseImageSeed,
  qualityPresetsForModel,
  resolveQualityPreset,
  stepsChangeOf,
  syncSamplingControls,
} from './batchImageSettings';

describe('parseImageSeed', () => {
  it('reads a typed seed across the 2**32 image space and leaves anything else random', () => {
    expect(parseImageSeed('390656711')).toBe(390656711);
    expect(parseImageSeed(' 7 ')).toBe(7);
    expect(parseImageSeed(String(IMAGE_MAX_SEED))).toBe(4294967295);
    expect(parseImageSeed(String(IMAGE_MAX_SEED + 1))).toBeNull();
    for (const t of ['', '  ', null, undefined, 'abc', '-3', '2.5']) expect(parseImageSeed(t)).toBeNull();
  });
});

describe('modelFamily', () => {
  it('classifies the catalog ids', () => {
    expect(modelFamily('auto')).toBe('auto');
    expect(modelFamily('zimage-turbo')).toBe('zimage');
    expect(modelFamily('flux-dev')).toBe('flux');
    expect(modelFamily('krea2-turbo')).toBe('krea-turbo');
    expect(modelFamily('krea2-raw')).toBe('krea-raw');
    expect(modelFamily('sd-xl')).toBe('sdxl');
    expect(modelFamily('krea/Krea-2-Raw')).toBe('krea-raw');
    expect(modelFamily('user-krea2-raw')).toBe('krea-raw');
    // "raw" inside a word of a user model's name is not the Raw checkpoint.
    expect(modelFamily('user-krea2-drawing-style')).toBe('krea-turbo');
    expect(modelFamily('user-krea2-strawberry')).toBe('krea-turbo');
    expect(modelFamily('sdxl-turbo')).toBe('sdxl-turbo');
    expect(modelFamily('realistic-vision')).toBe('sd');
    expect(modelFamily('sana-sprint')).toBe('sana');
    expect(modelFamily('sana-sprint-0.6b')).toBe('sana');
  });

  it('resolves Qwen-Image 2.1 ids, shipped and user, and leaves the editing model alone', () => {
    expect(modelFamily('qwen-image-21')).toBe('qwen-image-21');
    expect(modelFamily('user-qwen-image-21-foo')).toBe('qwen-image-21');
    expect(modelFamily('user-qwen-image-21-ft-fp8-xl')).toBe('qwen-image-21');
    expect(modelFamily('qwen-image-edit')).toBe('sd');
  });

  it('does not treat auto as Z-Image (the router may pick SDXL)', () => {
    expect(isZimageModel('auto')).toBe(false);
    expect(isZimageModel('zimage-turbo')).toBe(true);
  });
});

describe('loraFamilyFor', () => {
  it('maps an explicit model to the family its LoRAs name in applies_to', () => {
    expect(loraFamilyFor('zimage-turbo')).toBe('zimage');
    expect(loraFamilyFor('krea2-turbo')).toBe('krea2');
    expect(loraFamilyFor('krea2-raw')).toBe('krea2');
    expect(loraFamilyFor('sdxl-turbo')).toBe('sdxl');
    expect(loraFamilyFor('flux-dev')).toBe('flux');
    expect(loraFamilyFor('moss-image')).toBe('moss-image');
  });

  it('reads Auto as the model it renders with', () => {
    expect(loraFamilyFor('auto', 'krea2-turbo')).toBe('krea2');
    expect(loraFamilyFor('auto', 'zimage-turbo')).toBe('zimage');
  });

  it('reads Auto through the model it renders with in every LoRA family', () => {
    // The Settings choice can be a ComfyUI family; its LoRAs render there.
    expect(loraFamilyFor('auto', 'flux-dev')).toBe('flux');
    expect(loraFamilyFor('auto', 'sd-xl')).toBe('sdxl');
    expect(loraFamilyFor('auto', 'moss-image')).toBe('moss-image');
    // A model no LoRA names: the family matches no adapter row.
    expect(loraFamilyFor('auto', 'realistic-vision')).toBe('sd');
  });

  it('offers no LoRAs on Auto while the model it renders with is unknown', () => {
    expect(loraFamilyFor('auto', null)).toBeNull();
    expect(loraFamilyFor('auto', 'auto')).toBeNull();
  });

  it('ignores autoModel for an explicit model', () => {
    expect(loraFamilyFor('zimage-turbo', 'krea2-turbo')).toBe('zimage');
  });
});

describe('ignoresNegativeAndAnatomy', () => {
  it('is true on the guidance-0 path (Z-Image, Krea 2 Turbo)', () => {
    expect(ignoresNegativeAndAnatomy('zimage-turbo')).toBe(true);
    expect(ignoresNegativeAndAnatomy('krea2-turbo')).toBe(true);
  });

  it('is true for Sana Sprint, whose pipeline takes no negative prompt', () => {
    expect(ignoresNegativeAndAnatomy('sana-sprint')).toBe(true);
  });

  it('is false for Krea Raw, auto, and CFG families', () => {
    expect(ignoresNegativeAndAnatomy('krea2-raw')).toBe(false);
    expect(ignoresNegativeAndAnatomy('auto')).toBe(false);
    expect(ignoresNegativeAndAnatomy('flux-dev')).toBe(false);
    expect(ignoresNegativeAndAnatomy('sd-xl')).toBe(false);
  });
});

describe('quality presets', () => {
  it('gives sdxl-turbo its own 1-4 step CFG-free presets', () => {
    const presets = qualityPresetsForModel('sdxl-turbo');
    expect(presets.every((p) => p.steps <= 4 && p.guidance === 0)).toBe(true);
    // SDXL Base presets would run at numbers the validator clamps away.
    expect(qualityPresetsForModel('sd-xl').some((p) => p.steps === 25)).toBe(true);
  });

  it('gives Qwen-Image 2.1 the official template recipe and nothing faster', () => {
    const presets = qualityPresetsForModel('qwen-image-21');
    expect(presets.map((p) => p.value)).toEqual(['standard', 'high']);
    expect(presets.every((p) => p.guidance === 1.0)).toBe(true);
    expect(presets.every((p) => p.steps >= 25)).toBe(true);
    expect(presets.find((p) => p.value === 'standard').steps).toBe(25);
    const high = presets.find((p) => p.value === 'high').steps;
    expect(high).toBeGreaterThanOrEqual(40);
    expect(high).toBeLessThanOrEqual(50);
    expect(resolveQualityPreset('user-qwen-image-21-foo', 'flux-ultra')).toBe('standard');
    expect(qualityPresetsForModel('user-qwen-image-21-foo')).toBe(presets);
  });

  it('keeps the current preset when the new family offers it', () => {
    expect(resolveQualityPreset('sd-xl', 'fast')).toBe('fast');
    expect(resolveQualityPreset('zimage-turbo', 'standard')).toBe('standard');
  });

  it('falls back to the family default for an out-of-range preset', () => {
    expect(resolveQualityPreset('flux-dev', 'standard')).toBe('flux-quality');
    expect(resolveQualityPreset('krea2-raw', 'fast')).toBe('high');
    expect(resolveQualityPreset('zimage-turbo', 'flux-ultra')).toBe('standard');
    expect(resolveQualityPreset('sd-xl', undefined)).toBe('standard');
  });

  it('every family default exists in its own list', () => {
    for (const model of ['auto', 'zimage-turbo', 'flux-dev', 'krea2-turbo', 'krea2-raw', 'sd-xl', 'sdxl-turbo', 'realistic-vision', 'sana-sprint', 'qwen-image-21']) {
      const def = resolveQualityPreset(model, 'not-a-preset');
      expect(qualityPresetsForModel(model).map((p) => p.value)).toContain(def);
    }
  });
});

describe('clampQuantity', () => {
  it('clamps to 1..100', () => {
    expect(clampQuantity('0')).toBe(1);
    expect(clampQuantity('')).toBe(1);
    expect(clampQuantity('7')).toBe(7);
    expect(clampQuantity('250')).toBe(100);
  });
});

describe('buildFinalPrompts', () => {
  it('single mode: whole text is one prompt with Look & Feel appended', () => {
    expect(
      buildFinalPrompts({ inputMode: 'single', batchItems: 'a fox\nin snow', lookAndFeel: ' film grain ', quantity: 1 }),
    ).toEqual(['a fox\nin snow, film grain']);
  });

  it('bulk mode: one per non-empty line, repeated by quantity, no copy counter', () => {
    expect(
      buildFinalPrompts({ inputMode: 'bulk', batchItems: 'a\n\n b \n', lookAndFeel: '', quantity: 2 }),
    ).toEqual(['a', 'a', 'b', 'b']);
  });

  it('returns [] for empty input so callers can refuse to start', () => {
    expect(buildFinalPrompts({ inputMode: 'single', batchItems: '  ', lookAndFeel: 'x', quantity: 3 })).toEqual([]);
    expect(buildFinalPrompts({ inputMode: 'bulk', batchItems: '\n\n', lookAndFeel: '', quantity: 1 })).toEqual([]);
  });
});

describe('model install state', () => {
  const row = (id, extra) => ({ id, label: id, name: id, size_gb: 16, ...extra });
  const AUTO = { value: 'auto', label: 'Auto' };

  it('describes a missing model as needing Install, not as a first-use download', () => {
    const opt = imageModelOption(row('zimage-turbo', { is_downloaded: false, availability: 'downloadable' }));
    expect(opt.installed).toBe(false);
    expect(opt.description).toContain('not installed');
    expect(opt.description).toContain('Install downloads ~16 GB');
    expect(opt.description).not.toContain('first use');
    expect(imageModelOption(row('sd-xl', { is_downloaded: true })).installed).toBe(true);
  });

  it('blocks Generate for a picked model that is not installed', () => {
    const options = [AUTO, imageModelOption(row('krea2-turbo', { is_downloaded: false }))];
    const need = modelInstallNeed(options, 'krea2-turbo');
    expect(need.blocks).toBe(true);
    expect(need.option.value).toBe('krea2-turbo');
  });

  it('never blocks Auto, and points it at the recommended model when nothing is installed', () => {
    const none = [
      AUTO,
      imageModelOption(row('sd-xl', { is_downloaded: false })),
      imageModelOption(row('zimage-turbo', { is_downloaded: false, recommended: true })),
    ];
    expect(modelInstallNeed(none, 'auto')).toEqual({ option: none[2], blocks: false });
    const some = [AUTO, imageModelOption(row('sd-xl', { is_downloaded: true }))];
    expect(modelInstallNeed(some, 'auto')).toBeNull();
    expect(modelInstallNeed(some, 'sd-xl')).toBeNull();
  });
});

describe('Qwen-Image 2.1 guidance slider', () => {
  it('stops at the registry cfg_range upper bound (media_model_registry qwen-image-21: 1.0-5.0)', () => {
    expect(QWEN_IMAGE_21_GUIDANCE_MAX).toBe(5);
  });
  it('offers no preset outside that range', () => {
    for (const p of qualityPresetsForModel('qwen-image-21')) {
      expect(p.guidance).toBeGreaterThanOrEqual(1);
      expect(p.guidance).toBeLessThanOrEqual(QWEN_IMAGE_21_GUIDANCE_MAX);
    }
  });
});

// On Auto the controls are those of the model Auto renders with (auto_model of
// /batch-image/models), as if it had been picked; the selection stays Auto.
describe('Auto controls follow the model Auto renders with', () => {
  const autoParams = {
    model: 'auto', sampling_model: null, quality_preset: 'standard',
    width: 1024, height: 1024, steps: 9, steps_explicit: false, guidance: 0, max_workers: 2,
  };

  it('reads Auto as its model only once that model is known', () => {
    expect(controlsModelFor('auto', null)).toBe('auto');
    expect(controlsModelFor('auto', 'moss-image')).toBe('moss-image');
    expect(controlsModelFor('flux-dev', 'moss-image')).toBe('flux-dev');
  });

  it('takes the family preset, steps, guidance and workers when Auto renders with another family', () => {
    const p = syncSamplingControls(autoParams, 'moss-image');
    expect(p).toMatchObject({ model: 'auto', sampling_model: 'moss-image', quality_preset: 'standard', steps: 25, guidance: 2.5, max_workers: 1 });
    expect(syncSamplingControls(p, 'moss-image')).toBe(p);
  });

  it('gives the workers back when Auto leaves a one-at-a-time family, and keeps a choice made elsewhere', () => {
    const moss = syncSamplingControls(autoParams, 'moss-image');
    expect(moss.max_workers).toBe(1);
    expect(syncSamplingControls(moss, 'zimage-turbo')).toMatchObject({ sampling_model: 'zimage-turbo', max_workers: 2 });
    const three = { ...autoParams, sampling_model: 'zimage-turbo', max_workers: 3 };
    expect(syncSamplingControls(three, 'sd-xl').max_workers).toBe(3);
    const one = { ...autoParams, sampling_model: 'zimage-turbo', max_workers: 1 };
    expect(syncSamplingControls(one, 'sd-xl').max_workers).toBe(1);
  });

  it('keeps a typed step count when Auto moves, and resets it when a model is picked', () => {
    const typed = { ...autoParams, steps: 14, steps_explicit: true };
    expect(syncSamplingControls(typed, 'moss-image')).toMatchObject({ steps: 14, steps_explicit: true, guidance: 2.5 });
    expect(paramsForModel(typed, 'auto', 'moss-image')).toMatchObject({ steps: 25, steps_explicit: false });
  });

  it('waits for the model list, and falls back to Auto\'s own table when it names no model', () => {
    const saved = { ...autoParams, sampling_model: 'moss-image', quality_preset: 'high', steps: 50, guidance: 3 };
    expect(syncSamplingControls(saved, null, { listed: false })).toBe(saved);
    expect(syncSamplingControls(saved, null)).toMatchObject({ sampling_model: null, quality_preset: 'standard', steps: 9, guidance: 0 });
  });

  it('drops the Z-Image 2K canvas when Auto leaves Z-Image, and keeps a size the new family offers', () => {
    const twoK = { ...autoParams, sampling_model: 'zimage-turbo', quality_preset: 'high-2k', width: 2048, height: 2048 };
    expect(syncSamplingControls(twoK, 'flux-dev')).toMatchObject({ quality_preset: 'flux-quality', steps: 28, width: 1024, height: 1024 });
    const portrait = { ...autoParams, width: 832, height: 1216 };
    const offered = (w, h, model) => model === 'moss-image' && w === 832 && h === 1216;
    expect(syncSamplingControls(portrait, 'moss-image', { sizeOffered: offered })).toMatchObject({ width: 832, height: 1216 });
    expect(syncSamplingControls(autoParams, 'realistic-vision', { sizeOffered: () => false })).toMatchObject({ width: 512, height: 512, steps: 20 });
  });

  it('replaces a restored preset the picked model\'s family does not offer', () => {
    const restored = { ...autoParams, model: 'moss-image', quality_preset: 'flux-ultra', steps: 40, steps_explicit: true, guidance: 4 };
    expect(syncSamplingControls(restored, 'zimage-turbo')).toMatchObject({ model: 'moss-image', quality_preset: 'standard', steps: 40, guidance: 2.5 });
    const fine = { ...autoParams, model: 'sd-xl', quality_preset: 'high', steps: 35, guidance: 7.5 };
    expect(syncSamplingControls(fine, 'moss-image')).toBe(fine);
  });
});

describe('batch sampling notices', () => {
  it('lists each notice once, from the status route or the results', () => {
    expect(batchStepsNotices({ steps_notices: ['a', 'a ', '', null] })).toEqual(['a']);
    expect(batchStepsNotices({ results: [{ metadata: { steps_notice: 'x' } }, { metadata: {} }, { metadata: { steps_notice: 'x' } }] })).toEqual(['x']);
    expect(batchStepsNotices(null)).toEqual([]);
  });

  it('names an image\'s steps only when they differ from what was asked for', () => {
    expect(stepsChangeOf({ steps: 25, steps_requested: 50 })).toEqual({ steps: 25, requested: 50 });
    expect(stepsChangeOf({ steps: 9, steps_requested: 9 })).toBeNull();
    expect(stepsChangeOf({ steps: 9, steps_requested: null })).toBeNull();
    expect(stepsChangeOf({ steps: 9 })).toBeNull();
  });
});

describe('batch sampling changes, for lines in the reader\'s language', () => {
  const image = (metadata) => ({ success: true, metadata });
  const note = 'Auto renders with MOSS-Image (Settings > Stills): steps 9 → 25, guidance 0.0 → 2.5.';

  it('reads each change once from the images, with the model and the guidance sent', () => {
    const batch = {
      retry_data: { mode: 'text', params: { guidance: 0 } },
      results: [
        image({ model_used: 'moss-image', steps: 25, steps_requested: 9, guidance: 2.5, steps_notice: note }),
        image({ model_used: 'moss-image', steps: 25, steps_requested: 9, guidance: 2.5, steps_notice: note }),
        image({ model_used: 'moss-image', steps: 25, steps_requested: 25, guidance: 2.5 }),
      ],
    };
    expect(batchSamplingChanges(batch)).toEqual({
      changes: [{ model: 'moss-image', steps: { steps: 25, requested: 9 }, guidance: { guidance: 2.5, requested: 0 } }],
      unexplained: [],
    });
  });

  it('names no model for a prompt Auto placed, and keeps the steps line', () => {
    const batch = { results: [image({ model_used: 'auto', steps: 9, steps_requested: 25, guidance: 0, steps_notice: 'x' })] };
    expect(batchSamplingChanges(batch).changes).toEqual([{ model: null, steps: { steps: 9, requested: 25 }, guidance: null }]);
  });

  it('keeps the backend sentence for a notice the metadata cannot show', () => {
    const guidanceOnly = { results: [image({ model_used: 'moss-image', steps: 30, steps_requested: 30, guidance: 2.5, steps_notice: note })] };
    expect(batchSamplingChanges(guidanceOnly)).toEqual({ changes: [], unexplained: [note] });
    expect(batchSamplingChanges({ steps_notices: [note] })).toEqual({ changes: [], unexplained: [note] });
    expect(batchSamplingChanges(null)).toEqual({ changes: [], unexplained: [] });
  });
});
