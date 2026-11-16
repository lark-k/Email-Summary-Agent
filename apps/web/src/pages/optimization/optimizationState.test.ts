import { describe, expect, it } from 'vitest';

import {
  groupByArea,
  isConfigArea,
  listDelta,
  readSection,
  sectionSearch,
  valueText,
} from './optimizationState';

describe('optimization state', () => {
  it('reads the section from the URL and falls back to confirmations', () => {
    expect(readSection(new URLSearchParams('section=changes'))).toBe('changes');
    expect(readSection(new URLSearchParams('section=nope'))).toBe('confirmations');
    expect(readSection(new URLSearchParams())).toBe('confirmations');
    expect(sectionSearch('confirmations')).toBe('');
    expect(sectionSearch('suggestions')).toBe('?section=suggestions');
  });

  it('names known snapshot areas only', () => {
    expect(isConfigArea('filters')).toBe(true);
    expect(isConfigArea('toString')).toBe(false);
    expect(isConfigArea('future_area')).toBe(false);
  });

  it('groups changes by their root key in order', () => {
    const changes = [
      { path: ['groups', 'Sales', 'name'], kind: 'changed' as const, before: 'a', after: 'b' },
      { path: ['filters'], kind: 'added' as const, before: null, after: [] },
      { path: ['groups', 'Support'], kind: 'removed' as const, before: {}, after: null },
    ];

    expect(groupByArea(changes).map(({ area, changes: list }) => [area, list.length])).toEqual([
      ['groups', 2],
      ['filters', 1],
    ]);
  });

  it('lists what a list of plain values gained and lost', () => {
    expect(listDelta(['a', 'b'], ['b', 'c'])).toEqual({ added: ['c'], removed: ['a'] });
    expect(listDelta(null, ['a'])).toEqual({ added: ['a'], removed: [] });
    expect(listDelta([{ id: 1 }], [])).toBeNull();
    expect(listDelta('a', 'b')).toBeNull();
    expect(listDelta(null, null)).toBeNull();
  });

  it('writes values as text', () => {
    expect(valueText(3)).toBe('3');
    expect(valueText(false)).toBe('false');
    expect(valueText({ pattern: '^Sent from', flags: 2 })).toBe('/^Sent from/');
    expect(valueText({ a: 1 })).toBe('{\n  "a": 1\n}');
  });
});
