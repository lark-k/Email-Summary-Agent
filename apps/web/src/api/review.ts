import { useQuery } from '@tanstack/react-query';

import type { Page } from './client';
import { api } from './client';
import type { ThreadSummary } from './threads';
import { threadKeys } from './threads';

export const QUEUE_VIEWS = ['pending', 'license', 'quality'] as const;
export type QueueView = (typeof QUEUE_VIEWS)[number];

/** Why a thread is queued; an annotation of the matching field settles it. */
export const QUEUE_REASONS = [
  'low_confidence',
  'unclassified',
  'invalid_output',
  'example_disagreement',
  'possible_marketing',
  'unknown_group',
  'restricted',
  'license_review',
  'low_match_sample',
] as const;
export type QueueReason = (typeof QUEUE_REASONS)[number];

export function isQueueReason(value: unknown): value is QueueReason {
  return QUEUE_REASONS.includes(value as QueueReason);
}

export interface ReviewItem extends ThreadSummary {
  /** The riskiest first. */
  reasons: QueueReason[];
  /** Highest available reason score (0 to 1), or null when none can be scored. */
  risk: number | null;
}

export interface ReviewPage extends Page<ReviewItem> {
  /** License is a subset of pending. Quality contains only standalone samples. */
  view_counts: Record<QueueView, number>;
  /** License and at least one other mandatory review, before reason filtering and paging. */
  license_with_other_review: number;
  /** Threads per reason in this view, before the reason filter. */
  counts: Record<QueueReason, number>;
}

export interface ReviewParams {
  view: QueueView;
  reason?: QueueReason;
  groupId?: number;
  page?: number;
  pageSize?: number;
}

/** Under the thread keys, so an annotation, which reloads every thread view, reloads it too. */
export const reviewKeys = {
  list: (params: ReviewParams) => [...threadKeys.all, 'review', params] as const,
};

/** The queue, riskiest first; the previous page stays on screen while the next loads. */
export function useReviewQueue(params: ReviewParams) {
  return useQuery({
    queryKey: reviewKeys.list(params),
    queryFn: ({ signal }) =>
      api.get<ReviewPage>('/api/review', {
        query: {
          view: params.view === 'pending' ? undefined : params.view,
          reason: params.reason,
          group_id: params.groupId,
          page: params.page,
          page_size: params.pageSize,
        },
        signal,
      }),
    placeholderData: (previous, query) => {
      const last = query?.queryKey[2];
      if (
        last?.view === params.view &&
        last.groupId === params.groupId &&
        last.reason === params.reason
      ) {
        return previous;
      }
    },
  });
}
