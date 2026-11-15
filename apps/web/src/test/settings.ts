import type { ConfigItem, ConfigStatus } from '@/api/configs';
import type { CategoryPriority, FilterItem, GeneralSettings, GeneralValues } from '@/api/settings';

const ENVIRONMENT: GeneralValues = {
  company_domains: ['example.com'],
  digest_send_time: '09:00:00',
  body_retention_days: 180,
  example_retention_days: 365,
  eval_retention_days: 365,
  log_retention_days: 90,
  audit_retention_days: 730,
};

/** The send time and the mail body retention are saved in the console; the rest are defaults. */
export function generalSettings(overrides: Partial<GeneralSettings> = {}): GeneralSettings {
  return {
    ...ENVIRONMENT,
    digest_send_time: '08:30:00',
    body_retention_days: 30,
    timezone: 'Asia/Shanghai',
    saved: ['digest_send_time', 'body_retention_days'],
    defaults: ENVIRONMENT,
    ...overrides,
  };
}

export const CATEGORY_PRIORITIES: CategoryPriority[] = [
  { category: 'quote_extend', category_name: 'Quote( Extend)', priority: 'high' },
  { category: 'inquiry', category_name: 'Inquiry', priority: 'medium' },
  { category: 'demo', category_name: 'Demo', priority: 'medium' },
  { category: 'unclassified', category_name: 'Unclassified', priority: 'low' },
];

export function filterItem(overrides: Partial<FilterItem> = {}): FilterItem {
  return {
    id: 11,
    action: 'block',
    target: 'domain',
    value: 'ads.example',
    source: 'console',
    created_at: '2026-11-10T00:00:00Z',
    created_by_id: 1,
    ...overrides,
  };
}

/** A blocked domain and keyword from the console, and an allowed sender from the environment. */
export const FILTERS: FilterItem[] = [
  filterItem({
    id: null,
    action: 'allow',
    target: 'sender',
    value: 'billing@vendor.example',
    source: 'environment',
    created_at: null,
    created_by_id: null,
  }),
  filterItem(),
  filterItem({ id: 12, target: 'keyword', value: 'Unsubscribe' }),
];

function configItem(overrides: Partial<ConfigItem> = {}): ConfigItem {
  return {
    id: 1,
    pipeline_version_id: 1,
    example_set_version_id: null,
    content_hash: 'a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90',
    snapshot: {},
    created_by_id: null,
    created_at: '2026-11-01T00:00:00Z',
    ...overrides,
  };
}

export function configStatus({ pending = false } = {}): ConfigStatus {
  return {
    active: configItem(),
    candidate: pending
      ? configItem({
          id: 2,
          content_hash: 'ffee00112233445566778899aabbccddeeff00112233445566778899aabbccdd',
          created_by_id: 1,
          created_at: '2026-11-14T06:20:00Z',
        })
      : null,
  };
}
