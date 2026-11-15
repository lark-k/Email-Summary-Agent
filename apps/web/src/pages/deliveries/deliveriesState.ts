import type { DigestIssue, DigestPeriod, DigestStatus } from '@/api/digests';
import { DIGEST_PERIODS, DIGEST_STATUSES } from '@/api/digests';
import type { RecipientRuleItem } from '@/api/settings';
import { dayRangeOf, oneOf, pageSizeOf, positive, writePaging } from '@/app/urlParams';

export interface DeliveryFilters {
  period: DigestPeriod | undefined;
  ruleId: number | undefined;
  statuses: DigestStatus[];
  dateFrom: string | undefined;
  dateTo: string | undefined;
}

export interface DeliveryListState extends DeliveryFilters {
  page: number;
  pageSize: number;
}

export const NO_DELIVERY_FILTERS: DeliveryFilters = {
  period: undefined,
  ruleId: undefined,
  statuses: [],
  dateFrom: undefined,
  dateTo: undefined,
};

export function readDeliveryState(search: URLSearchParams): DeliveryListState {
  return {
    period: oneOf([search.get('period') ?? ''], DIGEST_PERIODS)[0],
    ruleId: positive(search.get('rule')),
    statuses: oneOf(search.getAll('status'), DIGEST_STATUSES),
    ...dayRangeOf(search.get('from'), search.get('to')),
    page: positive(search.get('page')) ?? 1,
    pageSize: pageSizeOf(search.get('size')),
  };
}

export function writeDeliveryState(state: DeliveryListState): URLSearchParams {
  const search = new URLSearchParams();
  if (state.period) search.set('period', state.period);
  if (state.ruleId) search.set('rule', String(state.ruleId));
  for (const s of state.statuses) search.append('status', s);
  if (state.dateFrom) search.set('from', state.dateFrom);
  if (state.dateTo) search.set('to', state.dateTo);
  writePaging(search, state.page, state.pageSize);
  return search;
}

export function activeDeliveryFilters(f: DeliveryFilters): number {
  return [f.period, f.ruleId, f.statuses.length > 0, f.dateFrom || f.dateTo].filter(Boolean).length;
}

const periodKey = (issue: DigestIssue) => `${issue.rule.id}|${issue.period}|${issue.business_date}`;

/** Why a digest cannot be resent, as the API's conflict code; undefined when it can. */
export function resendBlock(
  issue: DigestIssue,
  page: readonly DigestIssue[],
  rules: readonly RecipientRuleItem[] | undefined,
): 'not_latest_revision' | 'rule_inactive' | 'digest_in_progress' | undefined {
  const key = periodKey(issue);
  if (page.some((other) => periodKey(other) === key && other.revision > issue.revision)) {
    return 'not_latest_revision';
  }
  const rule = rules?.find((r) => r.id === issue.rule.id);
  if (rule && (!rule.enabled || rule.period !== issue.period)) return 'rule_inactive';
  if (issue.status !== 'sent' && issue.status !== 'failed') return 'digest_in_progress';
  return undefined;
}
