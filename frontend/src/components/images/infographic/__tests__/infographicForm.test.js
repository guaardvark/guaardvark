import { describe, expect, it } from 'vitest';
import {
  blockedReason,
  crowdedLabels,
  hashtagList,
  labelLines,
  letteredElements,
  quotedTextCount,
} from '../infographicForm';

describe('infographicForm', () => {
  it('reads labels and hashtags the way the backend does', () => {
    expect(labelLines(' ONE \n\n  TWO\n')).toEqual(['ONE', 'TWO']);
    expect(hashtagList('#LocalAI, SelfHosted  #GPU')).toEqual(['#LocalAI', 'SelfHosted', '#GPU']);
    expect(letteredElements({ title: ' T ', callouts: 'A\nB', footer: '', hashtags: 'x,y' }))
      .toEqual({ title: true, labels: 2, footer: false, hashtags: 2 });
  });

  it('counts quoted texts and leaves apostrophes alone', () => {
    expect(quotedTextCount(`Title reads "NEON HARBOR". Banner: 'OPEN ALL NIGHT'. It DOESN'T rain.`)).toBe(2);
    expect(quotedTextCount('“curly” and plain')).toBe(1);
    expect(quotedTextCount("IT'S what IT'S")).toBe(0);
    expect(quotedTextCount('')).toBe(0);
  });

  it('flags a crowded label count and offers an installed model without the limit', () => {
    const models = [
      { id: 'a', installed: true },
      { id: 'nc', installed: true, license_note: 'non-commercial' },
      { id: 'z', installed: true, crowded_at: 5 },
    ];
    expect(crowdedLabels(models, 'z', 4)).toBeNull();
    expect(crowdedLabels(models, 'a', 9)).toBeNull();
    expect(crowdedLabels(models, 'z', 5)).toMatchObject({ limit: 5, alternative: { id: 'a' } });
    // A licence-restricted model is never the suggestion.
    expect(crowdedLabels(models.slice(1), 'z', 5).alternative).toBeNull();
  });

  it('names what stops Generate', () => {
    const base = { mode: 'structured', scene: 'x', rawPrompt: '', model: 'a', hasInstalled: true };
    expect(blockedReason(base)).toBeNull();
    expect(blockedReason({ ...base, scene: ' ' })).toBe('images.infographic.blocked.noScene');
    expect(blockedReason({ ...base, mode: 'freeform' })).toBe('images.infographic.blocked.noPrompt');
    expect(blockedReason({ ...base, model: '' })).toBe('images.infographic.blocked.pickModel');
    expect(blockedReason({ ...base, hasInstalled: false })).toBe('images.infographic.blocked.noModel');
  });
});
