import type { Page } from '@/api/client';
import type {
  DailyDigest,
  DeliveryInfo,
  DigestIssue,
  DigestIssueDetail,
  DigestItem,
  WeeklyDigest,
} from '@/api/digests';
import type { ExclusionItem } from '@/api/exclusions';
import type { JobRun } from '@/api/jobs';
import type { RecipientRuleItem } from '@/api/settings';

const SALES = { address: 'sales@example.com', name: 'Sales' };
const SUPPORT = { address: 'support@example.com', name: 'Support' };

const COUNTS: [string, string, number][] = [
  ['quote_extend', 'Quote( Extend)', 1],
  ['quote_new', 'Quote( New)', 0],
  ['demo', 'Demo', 1],
  ['unclassified', 'Unclassified', 0],
];

export function digestItem(overrides: Partial<DigestItem> = {}): DigestItem {
  return {
    thread_id: 7,
    priority: 'high',
    category: 'quote_extend',
    customer: 'Northwind Traders',
    subject: 'Renewal quote for 50 seats',
    summary_en: 'Asks for a renewal quote for 50 seats.',
    summary_zh: '询问 50 个席位的续费报价。',
    ask: null,
    key_customer: false,
    status: 'new',
    groups: [SALES, SUPPORT],
    last_customer_message_at: '2026-11-12T02:30:00Z',
    pending: false,
    effective_config_id: 1,
    effective_config_hash: 'abc',
    ...overrides,
  };
}

const DEMO = digestItem({
  thread_id: 8,
  priority: 'low',
  category: 'demo',
  customer: 'Fabrikam',
  subject: 'Product demo next week',
  summary_en: 'Would like a product demo next week.',
  summary_zh: '希望下周安排一次产品演示。',
  status: 'in_progress',
  groups: [SUPPORT],
});

/** A day with a high-priority quote and a low-priority demo request. */
export function dailyDigest(overrides: Partial<DailyDigest> = {}): DailyDigest {
  return {
    business_date: '2026-11-12',
    timezone: 'Asia/Shanghai',
    period_start: '2026-11-11T16:00:00Z',
    period_end: '2026-11-12T16:00:00Z',
    scope: { group: null, category: null, customer: null, unassigned: false },
    sections: [
      {
        priority: 'high',
        categories: [{ category: 'quote_extend', name: 'Quote( Extend)', items: [digestItem()] }],
      },
      { priority: 'low', categories: [{ category: 'demo', name: 'Demo', items: [DEMO] }] },
    ],
    category_counts: COUNTS.map(([category, name, count]) => ({ category, name, count })),
    excluded: { marketing: 4, system_notifications: 1 },
    total: 2,
    late: [],
    ...overrides,
  };
}

export function weeklyDigest(overrides: Partial<WeeklyDigest> = {}): WeeklyDigest {
  return {
    week_start: '2026-11-02',
    week_end: '2026-11-08',
    timezone: 'Asia/Shanghai',
    period_start: '2026-11-01T16:00:00Z',
    period_end: '2026-11-08T16:00:00Z',
    scope: { group: null, category: null, customer: null, unassigned: false },
    category_counts: [
      { category: 'quote_extend', name: 'Quote( Extend)', count: 3, previous: 1 },
      { category: 'quote_new', name: 'Quote( New)', count: 0, previous: 2 },
      { category: 'demo', name: 'Demo', count: 2, previous: 2 },
      { category: 'unclassified', name: 'Unclassified', count: 0, previous: 0 },
    ],
    total: 5,
    previous_total: 3,
    excluded: { marketing: 6, system_notifications: 2 },
    unreplied_high: [digestItem()],
    late: [],
    ...overrides,
  };
}

export function delivery(overrides: Partial<DeliveryInfo> = {}): DeliveryInfo {
  return {
    id: 1,
    recipient: 'ops@example.com',
    status: 'sent',
    attempts: 1,
    provider_message_id: '<m1@mail.example>',
    error_code: null,
    error_detail: null,
    sent_at: '2026-11-13T00:30:00Z',
    updated_at: '2026-11-13T00:30:00Z',
    ...overrides,
  };
}

export function digestIssue(overrides: Partial<DigestIssue> = {}): DigestIssue {
  return {
    id: 21,
    rule: { id: 1, name: 'Sales daily' },
    period: 'daily',
    business_date: '2026-11-12',
    period_start: '2026-11-11T16:00:00Z',
    period_end: '2026-11-12T16:00:00Z',
    revision: 1,
    status: 'sent',
    language: 'en',
    subject: 'Daily digest · Nov 12',
    finalized_at: '2026-11-13T00:29:00Z',
    sent_at: '2026-11-13T00:30:00Z',
    error_code: null,
    effective_config_id: 1,
    effective_config_hash: '0123456789abcdef',
    deliveries: [
      delivery(),
      delivery({
        id: 2,
        recipient: 'lead@example.com',
        status: 'failed',
        attempts: 3,
        provider_message_id: null,
        error_code: 'smtp_rejected',
        error_detail: '550 mailbox unavailable',
        sent_at: null,
      }),
    ],
    ...overrides,
  };
}

/** A sent daily digest with one failed recipient, and a weekly one still being sent. */
export function issuePage(overrides: Partial<Page<DigestIssue>> = {}): Page<DigestIssue> {
  return {
    items: [
      digestIssue(),
      digestIssue({
        id: 22,
        rule: { id: 2, name: 'Support weekly' },
        period: 'weekly',
        business_date: '2026-11-02',
        status: 'finalized',
        language: 'zh-CN',
        sent_at: null,
        deliveries: [delivery({ id: 3, status: 'pending', sent_at: null })],
      }),
    ],
    total: 2,
    page: 1,
    page_size: 20,
    ...overrides,
  };
}

export function issueDetail(overrides: Partial<DigestIssueDetail> = {}): DigestIssueDetail {
  return {
    ...digestIssue(),
    rule_snapshot: null,
    content: null,
    body_html: '<h1>Daily digest</h1><p>2 threads</p>',
    body_text: 'Daily digest\n2 threads',
    ...overrides,
  };
}

export const RECIPIENT_RULES: RecipientRuleItem[] = [
  {
    id: 1,
    name: 'Sales daily',
    period: 'daily',
    groups: [],
    categories: [],
    customers: [],
    include_unassigned: false,
    recipients: ['ops@example.com', 'lead@example.com'],
    language: 'en',
    skip_if_empty: false,
    enabled: true,
    created_at: '2026-11-01T00:00:00Z',
    updated_at: '2026-11-01T00:00:00Z',
  },
  {
    id: 2,
    name: 'Support weekly',
    period: 'weekly',
    groups: [],
    categories: [],
    customers: [],
    include_unassigned: false,
    recipients: ['ops@example.com'],
    language: 'zh-CN',
    skip_if_empty: true,
    enabled: true,
    created_at: '2026-11-01T00:00:00Z',
    updated_at: '2026-11-01T00:00:00Z',
  },
];

export function jobRun(overrides: Partial<JobRun> = {}): JobRun {
  return {
    id: 41,
    job_name: 'sync',
    status: 'succeeded',
    attempt: 1,
    started_at: '2026-11-13T01:00:00Z',
    finished_at: '2026-11-13T01:00:12Z',
    processed_count: 12,
    details: {
      ingest: { processed: 12, duration_ms: 4200, skipped: 1 },
      classify: { processed: 5, duration_ms: 7300 },
      sync_run_id: 9,
      duration_ms: 12400,
    },
    error_code: null,
    error_detail: null,
    ...overrides,
  };
}

/** A finished sync, and a send that failed for good. */
export function jobPage(overrides: Partial<Page<JobRun>> = {}): Page<JobRun> {
  return {
    items: [
      jobRun(),
      jobRun({
        id: 40,
        job_name: 'send',
        status: 'failed',
        attempt: 2,
        processed_count: 0,
        details: { duration_ms: 850, retryable: false },
        error_code: 'digest_wait_timeout',
        error_detail: 'The digest was not finalized in time.',
      }),
    ],
    total: 2,
    page: 1,
    page_size: 20,
    ...overrides,
  };
}

export function exclusion(overrides: Partial<ExclusionItem> = {}): ExclusionItem {
  return {
    id: 31,
    kind: 'marketing',
    rule: 'blocked_domain',
    detail: 'domain: ads.example',
    source: 'live',
    created_at: '2026-11-12T03:00:00Z',
    message: {
      id: 301,
      thread_id: 9,
      subject: 'Black Friday: 50% off',
      from_address: 'deals@ads.example',
      from_name: 'Ads Weekly',
      internal_date: '2026-11-12T02:00:00Z',
      groups: [{ id: 2, ...SALES }],
    },
    ...overrides,
  };
}

export function exclusionPage(items: ExclusionItem[], total = items.length): Page<ExclusionItem> {
  return { items, total, page: 1, page_size: 20 };
}
