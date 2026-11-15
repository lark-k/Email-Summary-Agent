import { describe, expect, it } from 'vitest';

import { domainOf, excludedLink, readExcludedState, writeExcludedState } from './excludedState';

describe('excluded state', () => {
  it('lists ads unless the address asks for system notifications', () => {
    expect(readExcludedState(new URLSearchParams())).toMatchObject({ kind: 'marketing' });
    expect(readExcludedState(new URLSearchParams('kind=spam'))).toMatchObject({
      kind: 'marketing',
    });
    const state = readExcludedState(
      new URLSearchParams('kind=system_notification&group=1&from=2026-11-12&to=2026-11-10&page=2'),
    );
    expect(state).toEqual({
      kind: 'system_notification',
      groupId: 1,
      dateFrom: '2026-11-10',
      dateTo: '2026-11-12',
      page: 2,
      pageSize: 20,
    });
    expect(writeExcludedState(state).toString()).toBe(
      'kind=system_notification&group=1&from=2026-11-10&to=2026-11-12&page=2',
    );
  });

  it('links to the excluded list for a span of days and a group', () => {
    expect(excludedLink('marketing', '2026-11-02', '2026-11-08', 2)).toBe(
      '/excluded?group=2&from=2026-11-02&to=2026-11-08',
    );
    expect(excludedLink('system_notification', '2026-11-12', '2026-11-12', undefined)).toBe(
      '/excluded?kind=system_notification&from=2026-11-12&to=2026-11-12',
    );
  });

  it('takes the domain of a sender address', () => {
    expect(domainOf('Deals@Ads.Example')).toBe('ads.example');
    expect(domainOf('no-at-sign')).toBeUndefined();
    expect(domainOf('trailing@')).toBeUndefined();
    expect(domainOf(null)).toBeUndefined();
  });
});
