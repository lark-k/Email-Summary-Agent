import { describe, expect, it } from 'vitest';

import { activeFilters, readListState, writeListState } from './listState';

const read = (query: string) => readListState(new URLSearchParams(query));

describe('thread list state', () => {
  it('keeps valid License filters independently of the platform category', () => {
    const query = 'category=unclassified&license_intent=trial&license_status=pending';
    const state = read(query);
    expect(state.licenseIntent).toBe('trial');
    expect(state.licenseStatus).toBe('pending');
    expect(activeFilters(state)).toBe(3);
    expect(writeListState(state).toString()).toBe(query);
    expect(activeFilters(read('license_intent=other&license_status=unknown'))).toBe(0);
  });
  it('defaults to the latest customer mail, first page of 20', () => {
    expect(read('')).toEqual({
      groupId: undefined,
      customer: undefined,
      categories: [],
      priorities: [],
      statuses: [],
      needsReview: false,
      keyCustomers: false,
      dateFrom: undefined,
      dateTo: undefined,
      q: '',
      sort: 'last_customer_message_at',
      order: 'desc',
      page: 1,
      pageSize: 20,
    });
    expect(writeListState(read('')).toString()).toBe('');
  });

  it('round-trips every filter, the sort and the page', () => {
    const query =
      'group=2&customer=7&category=demo&category=quote_new&priority=high&status=new' +
      '&status=reopened&review=1&key=1&from=2026-11-01&to=2026-11-12&q=renewal&sort=confidence&order=asc' +
      '&page=3&size=50';

    const state = read(query);

    expect(state).toMatchObject({
      groupId: 2,
      customer: 7,
      categories: ['demo', 'quote_new'],
      priorities: ['high'],
      statuses: ['new', 'reopened'],
      needsReview: true,
      keyCustomers: true,
      dateFrom: '2026-11-01',
      dateTo: '2026-11-12',
      q: 'renewal',
      sort: 'confidence',
      order: 'asc',
      page: 3,
      pageSize: 50,
    });
    expect(writeListState(state).toString()).toBe(query);
    expect(activeFilters(state)).toBe(11);
  });

  it('reads the unassigned threads as a customer of their own', () => {
    const state = read('customer=unassigned');
    expect(state.customer).toBe('unassigned');
    expect(writeListState(state).toString()).toBe('customer=unassigned');
    expect(activeFilters(state)).toBe(1);
    expect(read('customer=0').customer).toBeUndefined();
    expect(read('customer=Northwind').customer).toBeUndefined();
  });

  it('drops malformed values instead of sending them to the API', () => {
    expect(
      read(
        'group=x&category=Quote%20New&priority=urgent&priority=low&status=closed' +
          '&from=2026-02-30&sort=subject&order=up&page=-1&size=7',
      ),
    ).toMatchObject({
      groupId: undefined,
      categories: [],
      priorities: ['low'],
      statuses: [],
      dateFrom: undefined,
      sort: 'last_customer_message_at',
      order: 'desc',
      page: 1,
      pageSize: 20,
    });
  });

  it('reads category codes with digits, as new categories may have', () => {
    expect(read('category=tier_2&category=2nd').categories).toEqual(['tier_2']);
  });

  it('puts dates in order and ignores repeated values', () => {
    expect(read('from=2026-11-12&to=2026-11-01&priority=high&priority=high')).toMatchObject({
      dateFrom: '2026-11-01',
      dateTo: '2026-11-12',
      priorities: ['high'],
    });
  });
});
