import type { QueueReason, ReviewItem, ReviewPage } from '@/api/review';

import { threadSummary } from './threads';

const NO_COUNTS: Record<QueueReason, number> = {
  low_confidence: 0,
  unclassified: 0,
  invalid_output: 0,
  possible_marketing: 0,
  example_disagreement: 0,
  unknown_group: 0,
  restricted: 0,
  license_review: 0,
  low_match_sample: 0,
};

export function reviewItem(overrides: Partial<ReviewItem> = {}): ReviewItem {
  return {
    ...threadSummary({ needs_review: true, confidence: 0.3 }),
    reasons: ['low_confidence'],
    risk: 0.7,
    ...overrides,
  };
}

/** An unclassified thread with an invalid output, then the low-confidence renewal quote. */
export const QUEUE: ReviewItem[] = [
  reviewItem({
    id: 9,
    subject: 'Question about invoices',
    customer: 'Contoso',
    category: 'unclassified',
    category_name: 'Unclassified',
    confidence: null,
    reasons: ['invalid_output', 'unclassified'],
    risk: 1,
  }),
  reviewItem(),
];

export function reviewPage(
  items: ReviewItem[] = QUEUE,
  counts: Partial<Record<QueueReason, number>> = {
    low_confidence: 1,
    unclassified: 1,
    invalid_output: 1,
    unknown_group: 3,
  },
): ReviewPage {
  return {
    items,
    total: items.length,
    page: 1,
    page_size: 20,
    view_counts: { pending: items.length, license: counts.license_review ?? 0, quality: 0 },
    license_with_other_review: 0,
    counts: { ...NO_COUNTS, ...counts },
  };
}
