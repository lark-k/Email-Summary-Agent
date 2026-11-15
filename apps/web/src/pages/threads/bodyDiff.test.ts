import { describe, expect, it } from 'vitest';

import { diffBody } from './bodyDiff';

const removed = (original: string, cleaned: string) =>
  diffBody(original, cleaned)
    .lines.filter((line) => !line.kept)
    .map((line) => line.text);

describe('body diff', () => {
  it('marks the quoted history and signature that cleaning removed', () => {
    const original = [
      'Hi team,',
      '',
      'Please send a quote.',
      '',
      'Best,',
      'Nina',
      '',
      'On Mon, Sales wrote:',
      '> Thanks for your order.',
    ].join('\n');

    const diff = diffBody(original, 'Hi team,\n\nPlease send a quote.');

    expect(diff.total).toBe(6);
    expect(diff.removed).toBe(4);
    // A blank line goes with the block that follows it.
    expect(removed(original, 'Hi team,\n\nPlease send a quote.')).toEqual([
      '',
      'Best,',
      'Nina',
      '',
      'On Mon, Sales wrote:',
      '> Thanks for your order.',
    ]);
  });

  it('ignores whitespace and line-ending differences', () => {
    const diff = diffBody('Hello   there,\r\n  see you\r\n', 'Hello there,\nsee you');

    expect(diff.removed).toBe(0);
    expect(diff.lines.map((line) => line.text)).toEqual(['Hello   there,', '  see you']);
  });

  it('matches lines in order, so a repeated line counts once', () => {
    expect(removed('Thanks\nQuote please\nThanks', 'Quote please\nThanks')).toEqual(['Thanks']);
  });

  it('marks everything when cleaning kept nothing', () => {
    expect(diffBody('Out of office\nBack Monday', '')).toMatchObject({ total: 2, removed: 2 });
  });

  it('stays fast on very long bodies', () => {
    const lines = Array.from({ length: 2000 }, (_, i) => `line ${i}`);
    const diff = diffBody(lines.join('\n'), lines.slice(0, 1000).join('\n'));

    expect(diff.removed).toBe(1000);
  });
});
