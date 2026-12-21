import type { Page } from '@/api/client';
import type { CustomerItem } from '@/api/customers';
import type { CategoryItem } from '@/api/settings';
import type { CategoryScore, MessageDetail, ThreadDetail, ThreadSummary } from '@/api/threads';

const SUPPORT = { id: 1, address: 'support@example.com', name: 'Support' };
const SALES = { id: 2, address: 'sales@example.com', name: 'Sales' };
const NORTHWIND = { id: 1, name: 'Northwind Traders' };
const FABRIKAM = { id: 2, name: 'Fabrikam' };

export function customerItem(overrides: Partial<CustomerItem> = {}): CustomerItem {
  return {
    id: 1,
    name: 'Northwind Traders',
    key_customer: true,
    domains: ['northwind.example'],
    emails: [],
    created_at: '2026-11-10T00:00:00Z',
    updated_at: '2026-11-12T00:00:00Z',
    ...overrides,
  };
}

/** Northwind is a key customer with a domain; Fabrikam is known by one free-mail sender. */
export const CUSTOMERS: CustomerItem[] = [
  customerItem({
    id: 2,
    name: 'Fabrikam',
    key_customer: false,
    domains: [],
    emails: ['li@qq.com'],
  }),
  customerItem(),
];

export const CATEGORY_PRIORITIES = [
  { category: 'quote_extend', category_name: 'Quote( Extend)', priority: 'medium' },
  { category: 'quote_new', category_name: 'Quote( New)', priority: 'high' },
  { category: 'demo', category_name: 'Demo', priority: 'low' },
  { category: 'unclassified', category_name: 'Unclassified', priority: 'medium' },
];

export const CLOSE_CATEGORY_SCORES: CategoryScore[] = [
  { code: 'quote_new', probability: 0.46 },
  { code: 'quote_extend', probability: 0.41 },
  { code: 'demo', probability: 0.13 },
];

export const WIDE_CATEGORY_SCORES: CategoryScore[] = [
  { code: 'quote_extend', probability: 0.35 },
  { code: 'quote_new', probability: 0.2 },
  { code: 'demo', probability: 0.15 },
  { code: 'legacy', probability: 0.15 },
  { code: 'renewal', probability: 0.15 },
];

const CATEGORY_NAMES_ZH: Record<string, string> = {
  quote_new: '报价新单',
  quote_extend: '报价续期',
};

/**
 * The catalog behind the filters: the categories above, plus one added but not activated
 * yet and one archived for good, which filters leave out.
 */
export const CATEGORIES: CategoryItem[] = [
  ...CATEGORY_PRIORITIES.map((row, position) => ({
    id: position + 1,
    code: row.category,
    name: row.category_name,
    name_zh: CATEGORY_NAMES_ZH[row.category] ?? '',
    description_en: '',
    description_zh: '',
    sort_order: position,
    archived: false,
    active: true,
    reserved: row.category === 'unclassified',
  })),
  ...[
    { id: 11, code: 'renewal', name: 'Renewal', archived: false },
    { id: 12, code: 'legacy', name: 'Legacy', archived: true },
  ].map((row) => ({
    ...row,
    name_zh: '',
    description_en: '',
    description_zh: '',
    sort_order: row.id,
    active: false,
    reserved: false,
  })),
];

export function threadSummary(overrides: Partial<ThreadSummary> = {}): ThreadSummary {
  return {
    id: 7,
    subject: 'Renewal quote for 50 seats',
    customer: 'Northwind Traders',
    assignment: { customer: NORTHWIND, source: 'domain', conflict: false, candidates: [] },
    suggestion: 'Northwind Traders',
    groups: [SALES, SUPPORT],
    category: 'quote_extend',
    category_name: 'Quote( Extend)',
    priority: 'high',
    status: 'new',
    pending: false,
    needs_review: false,
    confidence: 0.92,
    category_scores: [],
    summary_en: 'Asks for a renewal quote for 50 seats.',
    summary_zh: '询问 50 个席位的续费报价。',
    last_customer_message_at: '2026-11-12T02:30:00Z',
    last_message_at: '2026-11-12T03:00:00Z',
    message_count: 3,
    ...overrides,
  };
}

/** Two threads: a high-priority quote, and a demo request flagged for review. */
export function threadPage(overrides: Partial<Page<ThreadSummary>> = {}): Page<ThreadSummary> {
  return {
    items: [
      threadSummary(),
      threadSummary({
        id: 8,
        subject: 'Product demo next week',
        customer: 'Fabrikam',
        assignment: {
          customer: null,
          source: null,
          conflict: true,
          candidates: [NORTHWIND, FABRIKAM],
        },
        suggestion: 'Fabrikam',
        groups: [SUPPORT],
        category: 'demo',
        category_name: 'Demo',
        priority: 'low',
        status: 'replied',
        needs_review: true,
        confidence: 0.55,
        summary_en: 'Would like a product demo next week.',
        summary_zh: '希望下周安排一次产品演示。',
        message_count: 2,
      }),
    ],
    total: 2,
    page: 1,
    page_size: 20,
    ...overrides,
  };
}

export function message(overrides: Partial<MessageDetail> = {}): MessageDetail {
  return {
    id: 71,
    rfc_message_id: '<renewal-1@northwind.example>',
    subject: 'Renewal quote for 50 seats',
    from_address: 'buyer@northwind.example',
    from_name: 'Nina Buyer',
    to_addresses: ['sales@example.com'],
    cc_addresses: [],
    sender_kind: 'customer',
    sent_at: '2026-11-12T02:30:00Z',
    internal_date: '2026-11-12T02:30:00Z',
    body_text: [
      'Hi team,',
      '',
      'Please send a renewal quote for 50 seats.',
      '',
      'On Mon, Sales wrote:',
      '> Thanks for your order.',
    ].join('\n'),
    cleaned_body: 'Hi team,\n\nPlease send a renewal quote for 50 seats.',
    signature: 'Nina Buyer\nNorthwind Traders',
    locked_fields: [],
    result_source: 'live',
    attachment_names: ['seats.xlsx'],
    groups: [SALES],
    exclusion: null,
    ...overrides,
  };
}

/** A classified thread: the customer's request, our reply, and an auto-reply that was excluded. */
export function threadDetail(overrides: Partial<ThreadDetail> = {}): ThreadDetail {
  return {
    ...threadSummary(),
    quality_sample: false,
    claimed_at: null,
    first_message_at: '2026-11-12T02:30:00Z',
    classification: {
      confidence: 0.92,
      is_marketing: false,
      customer: 'Northwind Traders',
      ask: 'A renewal quote for 50 seats',
      signals: ['awaiting_reply', 'mentions_amount'],
      review_reasons: [],
      source: 'live',
      locked_fields: [],
      effective_config_hash: '3f9a1c0e7b2d4a6f8e1c3b5d7f9a1c0e7b2d4a6f8e1c3b5d7f9a1c0e7b2d4a6f',
      effective_config_id: 4,
      examples_used: [],
      updated_at: '2026-11-12T02:31:00Z',
    },
    messages: [
      message(),
      message({
        id: 72,
        rfc_message_id: '<reply-1@example.com>',
        from_address: 'ann@example.com',
        from_name: 'Ann Sales',
        to_addresses: ['buyer@northwind.example'],
        sender_kind: 'internal',
        internal_date: '2026-11-12T02:45:00Z',
        body_text: 'We will send it today.',
        cleaned_body: 'We will send it today.',
        signature: null,
        attachment_names: [],
      }),
      message({
        id: 73,
        rfc_message_id: '<auto-1@northwind.example>',
        subject: 'Automatic reply: away',
        sender_kind: 'customer',
        internal_date: '2026-11-12T03:00:00Z',
        body_text: 'I am out of the office until Monday.',
        cleaned_body: null,
        signature: null,
        attachment_names: [],
        exclusion: {
          kind: 'system_notification',
          rule: 'out_of_office',
          detail: null,
          source: 'live',
        },
      }),
    ],
    ...overrides,
  };
}
