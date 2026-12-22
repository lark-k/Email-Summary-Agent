import { describe, expect, it } from 'vitest';

import { activeReviewFilters, readReviewState, riskLevel, writeReviewState } from './reviewState';

describe('review queue address', () => {
  it('reads every reason and the group by default', () => {
    expect(readReviewState(new URLSearchParams())).toEqual({
      view: 'pending',
      reason: undefined,
      groupId: undefined,
      page: 1,
      pageSize: 20,
    });
  });

  it('round-trips a reason, a group and paging', () => {
    const search = new URLSearchParams('reason=unknown_group&group=2&page=3&size=50');
    const state = readReviewState(search);

    expect(state).toEqual({
      view: 'pending',
      reason: 'unknown_group',
      groupId: 2,
      page: 3,
      pageSize: 50,
    });
    expect(writeReviewState(state).toString()).toBe(search.toString());
    expect(activeReviewFilters(state)).toBe(2);
  });

  it.each([
    [
      'view=license&reason=unclassified&group=2&page=3&size=50',
      'view=license&reason=unclassified&group=2&page=3&size=50',
    ],
    ['reason=license_review&group=2&page=3&size=50', 'view=license&group=2&page=3&size=50'],
    ['reason=low_match_sample', 'view=quality'],
    ['view=quality&reason=low_confidence&group=3&size=10', 'view=quality&group=3&size=10'],
    ['view=quality&reason=license_review', 'view=quality'],
    ['view=pending&reason=possible_marketing', 'reason=possible_marketing'],
    ['view=other&size=12', ''],
  ])('normalizes %s to %s', (url, expected) => {
    const state = readReviewState(new URLSearchParams(url));
    expect(writeReviewState(state).toString()).toBe(expected);
    expect(readReviewState(new URLSearchParams(expected))).toEqual(state);
  });

  it('ignores an unknown reason and a bad group', () => {
    const state = readReviewState(new URLSearchParams('reason=spam&group=-1'));

    expect(state.reason).toBeUndefined();
    expect(state.groupId).toBeUndefined();
    expect(writeReviewState(state).toString()).toBe('');
    expect(activeReviewFilters(state)).toBe(0);
  });
});

describe('risk level', () => {
  it('does not assign a level without a score', () => {
    expect(riskLevel(null)).toBeNull();
  });

  it.each([
    [1, 'high'],
    [0.8, 'high'],
    [0.79, 'medium'],
    [0.5, 'medium'],
    [0.49, 'low'],
    [0, 'low'],
  ])('reads %s as %s', (risk, level) => {
    expect(riskLevel(risk)).toBe(level);
  });
});
