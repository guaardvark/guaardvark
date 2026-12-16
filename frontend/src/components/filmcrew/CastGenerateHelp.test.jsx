import React from 'react';
import { render, screen } from '@testing-library/react';
import { describe, it, expect } from 'vitest';
import i18n from 'i18next';
import { GenerateButtonsHelp, generateButtonKey, planButtonKey } from './CastGenerateHelp';

const t = (key, opts) => i18n.t(key, opts);

describe('Cast Generate hints name the buttons that are there (#563)', () => {
  it('picks the Generate label the way the button does', () => {
    expect(t(generateButtonKey({}))).toBe('Generate base sheet (no LoRA)');
    expect(t(generateButtonKey({ lora_path: '/l.safetensors' }))).toBe('Generate with trained LoRA');
    expect(t(planButtonKey({}))).toBe('Plan reference sheet');
    expect(t(planButtonKey({ bible: 'x' }))).toBe('Re-plan sheet');
  });

  it('progress hints and the empty sheet name the current Generate button', () => {
    for (const subject of [{}, { lora_path: '/l.safetensors' }]) {
      const button = t(generateButtonKey(subject));
      expect(t('cast.generate.progressPlanned', { total: 32, button })).toContain(`"${button}"`);
      expect(t('cast.generate.progressPartial', { done: 3, total: 32, button })).toContain(`"${button}"`);
      expect(t('cast.generate.progressPartialFailed', { done: 3, total: 32, failed: 1, button }))
        .toContain(`"${button}"`);
      expect(t('cast.generate.emptySheet', { plan: t(planButtonKey(subject)), button })).toContain(button);
    }
    for (const key of ['progressPlanned', 'progressPartial', 'progressPartialFailed', 'emptySheet']) {
      expect(t(`cast.generate.${key}`)).not.toContain('Generate images');
    }
  });

  it('says what each button does: planning draws nothing, Generate draws', () => {
    const { rerender } = render(<GenerateButtonsHelp subject={{}} />);
    expect(screen.getByText(/writes the shot list only: no images, no GPU/)).toBeInTheDocument();
    expect(screen.getByText('Plan reference sheet')).toBeInTheDocument();
    expect(screen.getByText('Generate base sheet (no LoRA)')).toBeInTheDocument();
    expect(screen.getByText(/train base/)).toBeInTheDocument();

    rerender(<GenerateButtonsHelp subject={{ bible: 'x', lora_path: '/l.safetensors' }} />);
    expect(screen.getByText('Re-plan sheet')).toBeInTheDocument();
    expect(screen.getByText('Generate with trained LoRA')).toBeInTheDocument();
    expect(screen.getByText(/with the trained LoRA/)).toBeInTheDocument();
  });
});
