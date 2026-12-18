import { keepPreviousData, useQuery } from '@tanstack/react-query';

import type { Page } from './client';
import { api } from './client';
import type { ThreadSummary } from './threads';
import { threadKeys } from './threads';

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
] as const;
export type QueueReason = (typeof QUEUE_REASONS)[number];

export function isQueueReason(value: unknown): value is QueueReason {
  return QUEUE_REASONS.includes(value as QueueReason);
}

export interface ReviewItem extends ThreadSummary {
  /** The riskiest first. */
  reasons: QueueReason[];
  /** 0 to 1; how likely the result is wrong. */
  risk: number;
}

export interface ReviewPage extends Page<ReviewItem> {
  /** Threads per reason in the group, whatever reason is filtered. */
  counts: Record<QueueReason, number>;
}

export interface ReviewParams {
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
export function useReviewQueue(params: ReviewParams, enabled = true) {
  return useQuery({
    enabled,
    queryKey: reviewKeys.list(params),
    queryFn: ({ signal }) =>
      api.get<ReviewPage>('/api/review', {
        query: {
          reason: params.reason,
          group_id: params.groupId,
          page: params.page,
          page_size: params.pageSize,
        },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}
