import type { QueueView } from '@/api/review';
import { QUEUE_REASONS, QUEUE_VIEWS } from '@/api/review';
import { oneOf, pageSizeOf, positive, writePaging } from '@/app/urlParams';

// The two dedicated workflows already have an entry in the view switcher.
export const FILTER_REASONS = QUEUE_REASONS.filter(
  (reason) => reason !== 'license_review' && reason !== 'low_match_sample',
);

export interface ReviewFilters {
  /** Every reason when undefined. */
  reason: (typeof FILTER_REASONS)[number] | undefined;
  groupId: number | undefined;
}

export interface ReviewListState extends ReviewFilters {
  view: QueueView;
  page: number;
  pageSize: number;
}

export const NO_REVIEW_FILTERS: ReviewFilters = { reason: undefined, groupId: undefined };

export function readReviewState(search: URLSearchParams): ReviewListState {
  const reason = search.get('reason') ?? '';
  const linkedView =
    reason === 'license_review' ? 'license' : reason === 'low_match_sample' ? 'quality' : 'pending';
  const view = oneOf([search.get('view') ?? ''], QUEUE_VIEWS)[0] ?? linkedView;
  return {
    view,
    reason: view === 'quality' ? undefined : oneOf([reason], FILTER_REASONS)[0],
    groupId: positive(search.get('group')),
    page: positive(search.get('page')) ?? 1,
    pageSize: pageSizeOf(search.get('size')),
  };
}

export function writeReviewState(state: ReviewListState): URLSearchParams {
  const search = new URLSearchParams();
  if (state.view !== 'pending') search.set('view', state.view);
  if (state.view !== 'quality' && state.reason) search.set('reason', state.reason);
  if (state.groupId) search.set('group', String(state.groupId));
  writePaging(search, state.page, state.pageSize);
  return search;
}

export function activeReviewFilters(f: ReviewFilters): number {
  return [f.reason, f.groupId].filter(Boolean).length;
}

export type RiskLevel = 'high' | 'medium' | 'low';

export function riskLevel(risk: number): RiskLevel;
export function riskLevel(risk: number | null): RiskLevel | null;
export function riskLevel(risk: number | null): RiskLevel | null {
  if (risk === null) return null;
  if (risk >= 0.8) return 'high';
  if (risk >= 0.5) return 'medium';
  return 'low';
}
