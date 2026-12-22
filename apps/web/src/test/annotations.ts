import type { AnnotationItem, ConfirmationItem } from '@/api/annotations';
import type { Page } from '@/api/client';

/** An admin's correction of the thread's category, waiting for confirmation. */
export function annotation(overrides: Partial<AnnotationItem> = {}): AnnotationItem {
  return {
    id: 31,
    thread_id: 7,
    message_id: null,
    stage: 'classification',
    field: 'category',
    action: 'correct',
    old_value: 'quote_extend',
    new_value: 'quote_new',
    reason: 'They add seats to a new team; this is not a renewal.',
    created_by_id: 1,
    created_at: '2026-11-12T04:00:00Z',
    status: 'active',
    confirmation_status: 'pending',
    purpose: null,
    supersedes_id: null,
    revoked_by_id: null,
    revoked_at: null,
    effective_config_id: 4,
    ...overrides,
  };
}

export const annotationPage = (items: AnnotationItem[]): Page<AnnotationItem> => ({
  items,
  total: items.length,
  page: 1,
  page_size: 100,
});

export function confirmation(overrides: Partial<ConfirmationItem> = {}): ConfirmationItem {
  return {
    id: 51,
    annotation_id: 31,
    group_id: 45,
    purpose: 'train',
    category: 'quote_new',
    active: true,
    confirmed_by_id: 1,
    confirmed_at: '2026-11-12T05:00:00Z',
    supersedes_id: null,
    invalidated_by_id: null,
    invalidated_at: null,
    invalidated_reason: null,
    ...overrides,
  };
}
