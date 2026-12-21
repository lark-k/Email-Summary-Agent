import type { AnnotationField, MessageField, ThreadField } from '@/api/annotations';
import { MESSAGE_FIELDS } from '@/api/annotations';
import type { QueueReason } from '@/api/review';
import type { MessageDetail, ThreadDetail } from '@/api/threads';

/** What an annotation corrects: a field of the thread, or of one of its messages. */
export type AnnotationTarget =
  { field: ThreadField } | { field: MessageField; message: MessageDetail };

export function isMessageField(field: string): field is MessageField {
  return (MESSAGE_FIELDS as readonly string[]).includes(field);
}

/** Text fields where an empty value means "none". */
const NULLABLE_TEXT = new Set<AnnotationField>(['customer', 'ask']);
const TEXT = new Set<AnnotationField>(['cleaned_body', 'summary_en', 'summary_zh']);

/** The value the thread shows now, as the API takes it. */
export function currentValue(target: AnnotationTarget, thread: ThreadDetail): unknown {
  const row = thread.classification;
  if ('message' in target) {
    const { message } = target;
    switch (target.field) {
      case 'sender_kind':
        return message.sender_kind;
      case 'group_ids':
        return message.groups.map((group) => group.id).sort((a, b) => a - b);
      case 'cleaned_body':
        return message.cleaned_body ?? '';
      case 'exclusion':
        return message.exclusion?.kind ?? null;
    }
  }
  switch (target.field) {
    case 'category':
      // A pending thread shows a fallback label before a category is actually assigned.
      return thread.pending ? null : thread.category;
    case 'priority':
      return thread.priority;
    case 'needs_reply':
      return row?.signals.includes('awaiting_reply') ?? false;
    case 'customer':
      return row?.customer ?? null;
    case 'is_marketing':
      return row?.is_marketing ?? null;
    case 'summary_en':
      return thread.summary_en ?? '';
    case 'summary_zh':
      return thread.summary_zh ?? '';
    case 'ask':
      return row?.ask ?? null;
  }
}

/** A form value as the API stores it: trimmed text, "none" as null, sorted ids. */
export function normalizeValue(field: AnnotationField, value: unknown): unknown {
  if (NULLABLE_TEXT.has(field)) {
    const text = typeof value === 'string' ? value.trim() : '';
    return text || null;
  }
  if (TEXT.has(field)) return typeof value === 'string' ? value.trim() : '';
  if (field === 'group_ids') {
    return [...new Set(Array.isArray(value) ? (value as number[]) : [])].sort((a, b) => a - b);
  }
  if (field === 'exclusion') return value || null;
  return value ?? null;
}

export function sameValue(field: AnnotationField, a: unknown, b: unknown): boolean {
  return JSON.stringify(normalizeValue(field, a)) === JSON.stringify(normalizeValue(field, b));
}

/**
 * The correction that settles a queue reason; an unknown group is corrected on the latest
 * kept customer mail that reached none. Null when the thread offers nothing to correct.
 */
export function reviewTarget(reason: QueueReason, thread: ThreadDetail): AnnotationTarget | null {
  switch (reason) {
    case 'license_review':
      return null;
    case 'low_match_sample':
      return thread.quality_sample ? { field: 'category' } : null;
    case 'low_confidence':
    case 'invalid_output':
    case 'unclassified':
    case 'example_disagreement':
    case 'restricted':
      return { field: 'category' };
    case 'possible_marketing':
      return { field: 'is_marketing' };
    case 'unknown_group': {
      const message = thread.messages.findLast(
        (m) =>
          !m.exclusion &&
          m.sender_kind === 'customer' &&
          m.groups.length === 0 &&
          !m.locked_fields.includes('group_ids'),
      );
      return message ? { field: 'group_ids', message } : null;
    }
  }
}

/** Long text fields, which history shows clipped and the editor shows as a text area. */
export function isLongText(field: AnnotationField): boolean {
  return TEXT.has(field) || field === 'ask';
}
