import { describe, expect, it } from 'vitest';

import { UNREPLIED_STATUSES, threadListLink } from './threadListLink';

const DAY = '2026-11-12';

describe('overview thread links', () => {
  it('names the unreplied statuses in the list order, without replied', () => {
    expect(UNREPLIED_STATUSES).toEqual(['new', 'in_progress', 'reopened']);
  });

  it('carries the day, group, customer and priority', () => {
    expect(threadListLink({ date: DAY, groupId: 2, customer: 1, priorities: ['high'] })).toBe(
      '/threads?group=2&customer=1&priority=high&from=2026-11-12&to=2026-11-12',
    );
  });

  it('carries a category, including one with no threads', () => {
    expect(threadListLink({ date: DAY, categories: ['inquiry'] })).toBe(
      '/threads?category=inquiry&from=2026-11-12&to=2026-11-12',
    );
  });

  it('carries unreplied statuses for one customer, and the unassigned bucket', () => {
    expect(threadListLink({ date: DAY, customer: 1, statuses: UNREPLIED_STATUSES })).toBe(
      '/threads?customer=1&status=new&status=in_progress&status=reopened&from=2026-11-12&to=2026-11-12',
    );
    expect(
      threadListLink({
        date: '2026-11-03',
        groupId: 2,
        customer: 'unassigned',
        statuses: UNREPLIED_STATUSES,
      }),
    ).toBe(
      '/threads?group=2&customer=unassigned&status=new&status=in_progress&status=reopened&from=2026-11-03&to=2026-11-03',
    );
  });
});
