import { describe, expect, it } from 'vitest';

import { bibleReach } from './bibleLimit';

describe('bibleReach', () => {
  it('counts what a prompt reads: no name in front, single spaces', () => {
    expect(bibleReach('Ruby:  red hair,\n green coat', 'Ruby', 480)).toEqual({ count: 20, over: false, lastWords: '' });
    expect(bibleReach('', 'Ruby', 480).count).toBe(0);
    expect(bibleReach('Ruby', 'Ruby', 480).count).toBe(4);
  });

  it('names the last words read when the text is longer', () => {
    const reach = bibleReach('one two three four five, six seven', '', 27);
    expect(reach).toEqual({ count: 34, over: true, lastWords: 'two three four five' });
  });

  it('says nothing about a limit it was not given', () => {
    expect(bibleReach('a long text', '', undefined).over).toBe(false);
  });
});
