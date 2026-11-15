import type { QueueReason } from '@/api/review';
import { QUEUE_REASONS } from '@/api/review';
import { oneOf, pageSizeOf, positive, writePaging } from '@/app/urlParams';

export interface ReviewFilters {
  /** Every reason when undefined. */
  reason: QueueReason | undefined;
  groupId: number | undefined;
}

export interface ReviewListState extends ReviewFilters {
  page: number;
  pageSize: number;
}

export const NO_REVIEW_FILTERS: ReviewFilters = { reason: undefined, groupId: undefined };

export function readReviewState(search: URLSearchParams): ReviewListState {
  return {
    reason: oneOf([search.get('reason') ?? ''], QUEUE_REASONS)[0],
    groupId: positive(search.get('group')),
    page: positive(search.get('page')) ?? 1,
    pageSize: pageSizeOf(search.get('size')),
  };
}

export function writeReviewState(state: ReviewListState): URLSearchParams {
  const search = new URLSearchParams();
  if (state.reason) search.set('reason', state.reason);
  if (state.groupId) search.set('group', String(state.groupId));
  writePaging(search, state.page, state.pageSize);
  return search;
}

export function activeReviewFilters(f: ReviewFilters): number {
  return [f.reason, f.groupId].filter(Boolean).length;
}

export type RiskLevel = 'high' | 'medium' | 'low';

export function riskLevel(risk: number): RiskLevel {
  if (risk >= 0.8) return 'high';
  if (risk >= 0.5) return 'medium';
  return 'low';
}
