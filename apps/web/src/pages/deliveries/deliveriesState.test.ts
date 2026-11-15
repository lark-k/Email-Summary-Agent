import { describe, expect, it } from 'vitest';

import { digestIssue, RECIPIENT_RULES } from '@/test/digests';

import { readDeliveryState, resendBlock, writeDeliveryState } from './deliveriesState';

describe('deliveries state', () => {
  it('reads the filters and drops what is malformed', () => {
    const state = readDeliveryState(
      new URLSearchParams(
        'period=weekly&rule=2&status=failed&status=bogus&from=2026-11-10&to=2026-11-01&size=50',
      ),
    );
    expect(state).toEqual({
      period: 'weekly',
      ruleId: 2,
      statuses: ['failed'],
      dateFrom: '2026-11-01',
      dateTo: '2026-11-10',
      page: 1,
      pageSize: 50,
    });
    expect(readDeliveryState(new URLSearchParams('period=monthly&size=7'))).toMatchObject({
      period: undefined,
      pageSize: 20,
    });
    expect(writeDeliveryState(state).toString()).toBe(
      'period=weekly&rule=2&status=failed&from=2026-11-01&to=2026-11-10&size=50',
    );
  });

  it('allows a resend of the latest sent or failed revision of an active rule only', () => {
    const sent = digestIssue();
    expect(resendBlock(sent, [sent], RECIPIENT_RULES)).toBeUndefined();
    expect(resendBlock({ ...sent, status: 'failed' }, [sent], RECIPIENT_RULES)).toBeUndefined();

    const newer = digestIssue({ id: 23, revision: 2, status: 'finalized' });
    expect(resendBlock(sent, [newer, sent], RECIPIENT_RULES)).toBe('not_latest_revision');
    expect(resendBlock(newer, [newer, sent], RECIPIENT_RULES)).toBe('digest_in_progress');

    const disabled = RECIPIENT_RULES.map((r) => (r.id === 1 ? { ...r, enabled: false } : r));
    expect(resendBlock(sent, [sent], disabled)).toBe('rule_inactive');
    const weekly = RECIPIENT_RULES.map((r) =>
      r.id === 1 ? { ...r, period: 'weekly' as const } : r,
    );
    expect(resendBlock(sent, [sent], weekly)).toBe('rule_inactive');

    expect(resendBlock(sent, [sent], undefined)).toBeUndefined();
  });
});
