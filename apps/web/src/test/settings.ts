import type { ConfigItem, ConfigStatus } from '@/api/configs';
import type {
  CategoryItem,
  CategoryPriority,
  FilterItem,
  GeneralSettings,
  GeneralValues,
} from '@/api/settings';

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

/** An active category, Inquiry unless overridden. */
export function categoryItem(overrides: Partial<CategoryItem> = {}): CategoryItem {
  return {
    id: 1,
    code: 'inquiry',
    name: 'Inquiry',
    name_zh: '咨询',
    description_en: 'General product questions.',
    description_zh: '一般产品咨询。',
    sort_order: 0,
    archived: false,
    active: true,
    reserved: false,
    ...overrides,
  };
}

/**
 * The working copy: two in use, one added but not activated, one archived and waiting for
 * activation, one archived for good, and Unclassified.
 */
export const CATEGORIES: CategoryItem[] = [
  categoryItem({ id: 1, code: 'quote_extend', name: 'Quote( Extend)', name_zh: '报价（续费）' }),
  categoryItem({ id: 2, sort_order: 1 }),
  categoryItem({
    id: 3,
    code: 'renewal_2',
    name: 'Renewal',
    name_zh: '续约',
    description_en: '',
    description_zh: '',
    sort_order: 2,
    active: false,
  }),
  categoryItem({
    id: 4,
    code: 'demo',
    name: 'Demo',
    name_zh: '演示',
    sort_order: 3,
    archived: true,
  }),
  categoryItem({
    id: 6,
    code: 'unclassified',
    name: 'Unclassified',
    name_zh: '未归类',
    description_en: 'Nothing else fits.',
    sort_order: 4,
    reserved: true,
  }),
  categoryItem({
    id: 5,
    code: 'legacy',
    name: 'Legacy',
    name_zh: '旧类别',
    sort_order: 5,
    archived: true,
    active: false,
  }),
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
