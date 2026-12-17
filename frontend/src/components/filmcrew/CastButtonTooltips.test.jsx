import { describe, it, expect } from 'vitest';
import i18n from 'i18next';
import { planTooltip, trainTooltip } from './CastGenerateHelp';

const t = (key, opts) => i18n.t(key, opts);

describe('Cast member buttons say what they do (#581)', () => {
  it('Train LoRA names the counts the page has and the minimum', () => {
    const text = trainTooltip(t, 8, 3);
    expect(text).toContain('8 training-set images');
    expect(text).toContain('3 approved samples');
    expect(text).toContain('at least 4 images');
    expect(text).not.toContain('Same run');
  });

  it('the second Train LoRA says it is the same run', () => {
    expect(trainTooltip(t, 1, 1, { sameRun: true }))
      .toMatch(/1 training-set image \+ 1 approved sample\..*Same run as Train LoRA under Training Data\./);
  });

  it('Re-plan warns that the sheet goes and names the Generate button', () => {
    expect(planTooltip(t, { bible: 'x' })).toBe(
      'Discards this sheet, approved samples too, and plans a new one. To add shots, use Generate base sheet (no LoRA).');
    expect(planTooltip(t, { bible: 'x', lora_path: '/l.safetensors' })).toContain('Generate with trained LoRA');
    expect(planTooltip(t, {})).toContain('without drawing them');
  });

  it('Import LoRA and the Training Data line have their text', () => {
    expect(t('cast.versions.importTooltip')).toContain('No photos needed');
    expect(t('cast.trainingData.sheetOptional')).toContain('optional');
  });
});
