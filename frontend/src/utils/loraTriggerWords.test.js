import { describe, expect, it } from 'vitest';
import { lookupTriggerWords, promptHasWord, triggerWordsNeeded, triggerWordsOf, withTriggerWords } from './loraTriggerWords';

describe('triggerWordsOf', () => {
  it('reads trigger_words, trimmed, without blanks or repeats', () => {
    expect(triggerWordsOf({ trigger_words: [' gouache ', '', 'Gouache', 'ohwx man', null] })).toEqual(['gouache', 'ohwx man']);
  });

  it('is empty when a row has none (older entries)', () => {
    expect(triggerWordsOf({})).toEqual([]);
    expect(triggerWordsOf({ trigger_words: 'gouache' })).toEqual([]);
    expect(triggerWordsOf(null)).toEqual([]);
  });
});

describe('promptHasWord', () => {
  it('matches whole words in any case', () => {
    expect(promptHasWord('A Gouache painting', 'gouache')).toBe(true);
    expect(promptHasWord('gouachelike paint', 'gouache')).toBe(false);
    expect(promptHasWord('photo of ohwx man, smiling', 'ohwx man')).toBe(true);
    expect(promptHasWord('a <s0> token', '<s0>')).toBe(true);
    expect(promptHasWord('a (style) cat', '(style)')).toBe(true);
  });

  it('finds a word that starts or ends with punctuation right after a letter', () => {
    expect(promptHasWord('a<s0>', '<s0>')).toBe(true);
    expect(promptHasWord('xohwx man', 'ohwx man')).toBe(false);
  });

  it('ignores spacing differences', () => {
    expect(promptHasWord('ohwx  man', 'ohwx man')).toBe(true);
    expect(promptHasWord('ohwx\nman', 'ohwx  man')).toBe(true);
  });
});

describe('withTriggerWords', () => {
  it('puts missing words in front of a single prompt, once', () => {
    expect(withTriggerWords('a cat', ['gouache'], 'single')).toBe('gouache, a cat');
    expect(withTriggerWords('gouache, a cat', ['gouache'], 'single')).toBe('gouache, a cat');
    expect(withTriggerWords('a Gouache cat', ['gouache', 'thick paint'], 'single')).toBe('thick paint, a Gouache cat');
    expect(withTriggerWords('', ['gouache', 'thick paint'], 'single')).toBe('gouache, thick paint');
  });

  it('adds to every non-blank line in bulk mode and leaves blank lines alone', () => {
    expect(withTriggerWords('a cat\n\ngouache dog', ['gouache'], 'bulk')).toBe('gouache, a cat\n\ngouache dog');
    expect(withTriggerWords('\n', ['gouache'], 'bulk')).toBe('gouache');
  });

  it('leaves out words the Look & Feel field already adds to every prompt', () => {
    expect(withTriggerWords('a cat', ['gouache', 'thick paint'], 'single', 'Gouache style')).toBe('thick paint, a cat');
    expect(withTriggerWords('a cat', ['gouache'], 'bulk', 'gouache')).toBe('a cat');
  });

  it('does not add a word already there', () => {
    expect(withTriggerWords('a<s0>', ['<s0>'], 'single')).toBe('a<s0>');
  });

  it('changes nothing without words', () => {
    expect(withTriggerWords('a cat', [], 'single')).toBe('a cat');
    expect(withTriggerWords('a cat', ['  '], 'bulk')).toBe('a cat');
  });
});

describe('triggerWordsNeeded', () => {
  it('is false once every prompt has the words', () => {
    expect(triggerWordsNeeded('gouache, a cat', ['gouache'], 'single')).toBe(false);
    expect(triggerWordsNeeded('gouache cat\na dog', ['gouache'], 'bulk')).toBe(true);
    expect(triggerWordsNeeded('', ['gouache'], 'single')).toBe(true);
    expect(triggerWordsNeeded('a cat', ['gouache'], 'single', 'gouache')).toBe(false);
  });
});

describe('lookupTriggerWords', () => {
  const files = [
    { src: 'a.safetensors', trigger_words: ['alpha'] },
    { src: 'b.safetensors', trigger_words: ['beta', 'Card'] },
    { src: 'c.safetensors' },
  ];

  it('adds the picked file header words to the card words', () => {
    const preview = { src: null, files, trigger_words: ['card'] };
    expect(lookupTriggerWords(preview, 'b.safetensors')).toEqual(['card', 'beta']);
    expect(lookupTriggerWords(preview, null)).toEqual(['card']);
    expect(lookupTriggerWords(preview, 'c.safetensors')).toEqual(['card']);
  });

  it('drops the linked file words when another file is picked', () => {
    const preview = { src: 'a.safetensors', files, trigger_words: ['card', 'alpha'] };
    expect(lookupTriggerWords(preview, 'a.safetensors')).toEqual(['card', 'alpha']);
    expect(lookupTriggerWords(preview, 'c.safetensors')).toEqual(['card']);
  });

  it('works on a preview without the field', () => {
    expect(lookupTriggerWords({ files: [{ src: 'x' }] }, 'x')).toEqual([]);
    expect(lookupTriggerWords(null, 'x')).toEqual([]);
  });
});
