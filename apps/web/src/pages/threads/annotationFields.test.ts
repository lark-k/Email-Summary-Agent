import { describe, expect, it } from 'vitest';

import { message, threadDetail } from '@/test/threads';

import { currentValue, isMessageField, normalizeValue, sameValue } from './annotationFields';

describe('annotation fields', () => {
  it('reads the current value of thread fields', () => {
    const thread = threadDetail();
    expect(currentValue({ field: 'category' }, thread)).toBe('quote_extend');
    expect(currentValue({ field: 'priority' }, thread)).toBe('high');
    expect(currentValue({ field: 'needs_reply' }, thread)).toBe(true);
    expect(currentValue({ field: 'customer' }, thread)).toBe('Northwind Traders');
    expect(currentValue({ field: 'is_marketing' }, thread)).toBe(false);
    expect(currentValue({ field: 'ask' }, thread)).toBe('A renewal quote for 50 seats');
    expect(currentValue({ field: 'summary_zh' }, thread)).toBe('询问 50 个席位的续费报价。');
  });

  it('reads an unclassified thread as empty', () => {
    const thread = threadDetail({ classification: null, summary_en: null });
    expect(currentValue({ field: 'needs_reply' }, thread)).toBe(false);
    expect(currentValue({ field: 'customer' }, thread)).toBeNull();
    expect(currentValue({ field: 'is_marketing' }, thread)).toBeNull();
    expect(currentValue({ field: 'summary_en' }, thread)).toBe('');
  });

  it('reads the current value of message fields', () => {
    const thread = threadDetail();
    const auto = thread.messages[2]!;
    const groups = message({
      groups: [
        { id: 2, address: 'sales@example.com', name: 'Sales' },
        { id: 1, address: 'support@example.com', name: 'Support' },
      ],
    });
    expect(currentValue({ field: 'group_ids', message: groups }, thread)).toEqual([1, 2]);
    expect(currentValue({ field: 'sender_kind', message: auto }, thread)).toBe('customer');
    expect(currentValue({ field: 'exclusion', message: auto }, thread)).toBe('system_notification');
    expect(currentValue({ field: 'exclusion', message: message() }, thread)).toBeNull();
    expect(currentValue({ field: 'cleaned_body', message: auto }, thread)).toBe('');
  });

  it('stores trimmed text, none as null and sorted unique ids', () => {
    expect(normalizeValue('summary_en', '  Wants a quote. \n')).toBe('Wants a quote.');
    expect(normalizeValue('customer', '   ')).toBeNull();
    expect(normalizeValue('ask', ' A quote ')).toBe('A quote');
    expect(normalizeValue('exclusion', '')).toBeNull();
    expect(normalizeValue('exclusion', 'marketing')).toBe('marketing');
    expect(normalizeValue('group_ids', [3, 1, 3])).toEqual([1, 3]);
    expect(normalizeValue('needs_reply', false)).toBe(false);
  });

  it('compares values as they would be stored', () => {
    expect(sameValue('customer', '', null)).toBe(true);
    expect(sameValue('summary_en', 'Quote. ', 'Quote.')).toBe(true);
    expect(sameValue('group_ids', [2, 1], [1, 2])).toBe(true);
    expect(sameValue('is_marketing', true, false)).toBe(false);
    expect(sameValue('category', 'demo', 'quote_new')).toBe(false);
  });

  it('tells message fields from thread fields', () => {
    expect(isMessageField('cleaned_body')).toBe(true);
    expect(isMessageField('category')).toBe(false);
  });
});
