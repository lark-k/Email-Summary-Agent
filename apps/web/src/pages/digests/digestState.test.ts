import { describe, expect, it } from 'vitest';

import {
  activeDigestFilters,
  mondayOf,
  readDigestFilters,
  readWeek,
  writeDigestFilters,
} from './digestState';

describe('digest state', () => {
  it('reads the scope and drops what is malformed', () => {
    const search = new URLSearchParams(
      'group=2&category=quote_new&customer=3&priority=high&priority=urgent&priority=high',
    );
    expect(readDigestFilters(search)).toEqual({
      groupId: 2,
      category: 'quote_new',
      customer: 3,
      priorities: ['high'],
    });
    expect(
      readDigestFilters(new URLSearchParams('group=-1&category=Quote%20New&customer=none')),
    ).toEqual({
      groupId: undefined,
      category: undefined,
      customer: undefined,
      priorities: [],
    });
  });

  it('reads a category code with digits, as new categories may have', () => {
    expect(readDigestFilters(new URLSearchParams('category=tier_2')).category).toBe('tier_2');
    expect(readDigestFilters(new URLSearchParams('category=2nd')).category).toBeUndefined();
  });

  it('writes the scope back and counts the active filters', () => {
    const filters = {
      groupId: 1,
      category: 'demo',
      customer: 'unassigned' as const,
      priorities: ['high', 'low'] as const,
    };
    const search = new URLSearchParams();
    writeDigestFilters(search, { ...filters, priorities: [...filters.priorities] });
    expect(search.toString()).toBe(
      'group=1&category=demo&customer=unassigned&priority=high&priority=low',
    );
    expect(readDigestFilters(search).customer).toBe('unassigned');
    expect(activeDigestFilters({ ...filters, priorities: [] })).toBe(3);
    expect(activeDigestFilters({ ...filters, customer: undefined, priorities: [] })).toBe(2);
  });

  it('turns any day of a week into its Monday', () => {
    expect(mondayOf('2026-11-02')).toBe('2026-11-02');
    expect(mondayOf('2026-11-05')).toBe('2026-11-02');
    expect(mondayOf('2026-11-08')).toBe('2026-11-02');
    expect(readWeek(new URLSearchParams('week=2026-11-11'))).toBe('2026-11-09');
    expect(readWeek(new URLSearchParams('week=2026-02-30'))).toBeUndefined();
  });
});
