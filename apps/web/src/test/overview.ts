import dayjs from 'dayjs';

import type { Overview, TrendPoint } from '@/api/overview';

const CATEGORIES: [string, string][] = [
  ['tech_support_others_desktop', 'Tech support(Others-Desktop)'],
  ['tech_support_others_enterprise', 'Tech support(Others-Enterprise)'],
  ['tech_support_reset', 'Tech support(reset)'],
  ['tech_support_activation', 'Tech support(Activation)'],
  ['tech_support_others_app', 'Tech support(Others-App)'],
  ['invoice_extend', 'Invoice( Extend)'],
  ['invoice_new', 'Invoice( New)'],
  ['inquiry', 'Inquiry'],
  ['free_trial_new', 'Free Trial( New)'],
  ['quote_extend', 'Quote( Extend)'],
  ['quote_new', 'Quote( New)'],
  ['demo', 'Demo'],
  ['unclassified', 'Unclassified'],
];

export const GROUPS = [
  {
    id: 1,
    address: 'support@example.com',
    list_id: 'support.example.com',
    name: 'Support',
    enabled: true,
    created_at: '2026-11-01T00:00:00Z',
    updated_at: '2026-11-01T00:00:00Z',
  },
  {
    id: 2,
    address: 'sales@example.com',
    list_id: null,
    name: 'Sales',
    enabled: true,
    created_at: '2026-11-01T00:00:00Z',
    updated_at: '2026-11-01T00:00:00Z',
  },
];

/** Totals of the 13 days before the selected one, oldest first. */
const EARLIER = [3, 5, 2, 0, 0, 4, 6, 3, 2, 5, 1, 0, 4];

/**
 * The overview of `date` (Thursday 2026-11-12 by default): 6 threads, 1 high, 3 medium and
 * 2 low; 4 ads and 1 system notification; 4 threads the day before.
 */
export function overviewFixture({
  date = '2026-11-12',
  counts = { quote_extend: 2, inquiry: 2, demo: 1, unclassified: 1 } as Record<string, number>,
  priorities = { high: 1, medium: 3, low: 2 },
  excluded = { marketing: 4, system_notifications: 1 },
  group = null as Overview['group'],
} = {}): Overview {
  const total = priorities.high + priorities.medium + priorities.low;
  const first = dayjs(date).subtract(13, 'day');
  const trend: TrendPoint[] = EARLIER.map((n, i) => ({
    date: first.add(i, 'day').format('YYYY-MM-DD'),
    total: n,
    high: Math.min(n, 1),
    medium: Math.max(0, n - 1),
    low: 0,
    excluded: i % 3,
  }));
  trend.push({
    date,
    total,
    ...priorities,
    excluded: excluded.marketing + excluded.system_notifications,
  });
  return {
    date,
    timezone: 'Asia/Shanghai',
    group,
    total,
    categories: CATEGORIES.map(([category, name]) => ({
      category,
      name,
      count: counts[category] ?? 0,
    })),
    priorities: [
      { priority: 'high', count: priorities.high },
      { priority: 'medium', count: priorities.medium },
      { priority: 'low', count: priorities.low },
    ],
    excluded,
    trend,
  };
}
