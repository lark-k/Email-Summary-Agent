import type { Dayjs } from 'dayjs';
import dayjs from 'dayjs';

import type {
  GeneralField,
  GeneralSettings,
  GeneralUpdate,
  GeneralValues,
  RetentionField,
} from '@/api/settings';
import { RETENTION_FIELDS } from '@/api/settings';

export const SETTINGS_SECTIONS = [
  'general',
  'groups',
  'priorities',
  'recipients',
  'filters',
] as const;
export type SettingsSection = (typeof SETTINGS_SECTIONS)[number];

const DEFAULT_SECTION: SettingsSection = 'general';

export function readSection(search: URLSearchParams): SettingsSection {
  const value = search.get('section');
  return SETTINGS_SECTIONS.find((section) => section === value) ?? DEFAULT_SECTION;
}

/** The query string of a section; the default one has none. */
export function sectionSearch(section: SettingsSection): string {
  return section === DEFAULT_SECTION ? '' : `?section=${section}`;
}

const DOMAIN = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$/;
const EMAIL = /^[^\s@]+@[^\s@]+$/;

/** Lowercase, without a leading `@`, as the API stores it. */
export function cleanDomain(value: string): string {
  return value.trim().replace(/^@+/, '').toLowerCase();
}

export function isDomain(value: string): boolean {
  return DOMAIN.test(cleanDomain(value));
}

export function cleanEmail(value: string): string {
  return value.trim().toLowerCase();
}

export function isEmail(value: string): boolean {
  const email = cleanEmail(value);
  return EMAIL.test(email) && DOMAIN.test(email.slice(email.lastIndexOf('@') + 1));
}

/** Cleaned values without blanks or repeats, in their first order. */
export function uniqueValues(values: string[], clean: (value: string) => string): string[] {
  return [...new Set(values.map(clean).filter(Boolean))];
}

export interface GeneralFormValues extends Record<RetentionField, number | null> {
  company_domains: string[];
  digest_send_time: Dayjs | null;
}

const TIME = 'HH:mm';

/** `09:30:00` as today at 09:30, for the time picker. */
export function timeOf(value: string): Dayjs {
  const [hour = 0, minute = 0] = value.split(':').map(Number);
  return dayjs().hour(hour).minute(minute).second(0).millisecond(0);
}

export function formValuesOf(values: GeneralValues): GeneralFormValues {
  return {
    company_domains: values.company_domains,
    digest_send_time: timeOf(values.digest_send_time),
    ...(Object.fromEntries(RETENTION_FIELDS.map((field) => [field, values[field]])) as Record<
      RetentionField,
      number
    >),
  };
}

/** `09:30:00` as `09:30`. */
export function timeLabel(value: string): string {
  return value.slice(0, 5);
}

const sameList = (a: string[], b: string[]) =>
  a.length === b.length && a.every((value, i) => value === b[i]);

/**
 * The fields the form changed, as the API takes them; empty when nothing changed. Fields
 * the form has not registered yet count as unchanged.
 */
export function generalChanges(
  current: GeneralValues,
  form: Partial<GeneralFormValues>,
): GeneralUpdate {
  const changes: GeneralUpdate = {};
  const domains = uniqueValues(form.company_domains ?? current.company_domains, cleanDomain);
  if (!sameList(domains, current.company_domains)) changes.company_domains = domains;
  const time = form.digest_send_time?.format(TIME);
  if (time && time !== timeLabel(current.digest_send_time)) changes.digest_send_time = `${time}:00`;
  for (const field of RETENTION_FIELDS) {
    const days = form[field];
    if (typeof days === 'number' && days !== current[field]) changes[field] = days;
  }
  return changes;
}

/** Fields that shape processing results and so wait in the candidate configuration. */
export const CANDIDATE_FIELDS: readonly GeneralField[] = ['company_domains'];

export function isSaved(settings: GeneralSettings, field: GeneralField): boolean {
  return settings.saved.includes(field);
}
