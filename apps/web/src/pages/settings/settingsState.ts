import type { Dayjs } from 'dayjs';
import dayjs from 'dayjs';

import type { AffectedThread, CustomerInput, CustomerItem, RuleProposal } from '@/api/customers';
import { UNSAVED_CUSTOMER } from '@/api/customers';
import type {
  CategoryItem,
  GeneralField,
  GeneralSettings,
  GeneralUpdate,
  GeneralValues,
  RetentionField,
} from '@/api/settings';
import { MAX_CATEGORY_CODE, RETENTION_FIELDS } from '@/api/settings';

export const SETTINGS_SECTIONS = [
  'general',
  'groups',
  'customers',
  'users',
  'scopes',
  'categories',
  'classification',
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

/**
 * Where a category stands: in use; added but not activated yet; archived but still in use
 * until that is activated; or archived and out of use.
 */
export type CategoryState = 'active' | 'pending' | 'archiving' | 'archived';

export function categoryState(category: CategoryItem): CategoryState {
  if (category.archived) return category.active ? 'archiving' : 'archived';
  return category.active ? 'active' : 'pending';
}

/** A code suggested by the English name, e.g. `Contract Renewal` gives `contract_renewal`. */
export function codeOf(name: string): string {
  const code = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^[^a-z]+/, '')
    .slice(0, MAX_CATEGORY_CODE);
  return code.replace(/_+$/, '');
}

/** Opens the customers section with the form for a new customer of this name. */
export const ADD_CUSTOMER_PARAM = 'add';

/** The customers section, optionally opening the form for a new customer named `name`. */
export function addCustomerSearch(name: string): string {
  return `?${new URLSearchParams({ section: 'customers', [ADD_CUSTOMER_PARAM]: name })}`;
}

export interface CustomerFormValues {
  name: string;
  key_customer: boolean;
  domains: string[];
  emails: string[];
}

export function customerValuesOf(customer: CustomerItem | null, name = ''): CustomerFormValues {
  return {
    name: customer?.name ?? name,
    key_customer: customer?.key_customer ?? false,
    domains: customer?.domains ?? [],
    emails: customer?.emails ?? [],
  };
}

/** The form as the API takes it: trimmed, lowercase, without repeats. */
export function customerInputOf(values: CustomerFormValues): CustomerInput {
  return {
    name: values.name.trim(),
    key_customer: values.key_customer,
    domains: uniqueValues(values.domains, cleanDomain),
    emails: uniqueValues(values.emails, cleanEmail),
  };
}

const sameSet = (a: string[], b: string[]) =>
  a.length === b.length && a.every((value) => b.includes(value));

export interface CustomerChanges {
  /** Saved at once. */
  details: Partial<Pick<CustomerInput, 'name' | 'key_customer'>>;
  /** Saved together with moving the threads they change, after a preview. */
  rules: RuleProposal;
}

/** What an edit changes; a new customer changes everything it sets. */
export function customerChanges(
  customer: CustomerItem | null,
  input: CustomerInput,
): CustomerChanges {
  const details: CustomerChanges['details'] = {};
  const rules: RuleProposal = {};
  if (input.name !== customer?.name) details.name = input.name;
  if (input.key_customer !== (customer?.key_customer ?? false)) {
    details.key_customer = input.key_customer;
  }
  if (!sameSet(input.domains, customer?.domains ?? [])) rules.domains = input.domains;
  if (!sameSet(input.emails, customer?.emails ?? [])) rules.emails = input.emails;
  return { details, rules };
}

export interface PreviewCounts {
  /** Threads that move to the customer. */
  gained: number;
  /** Threads that leave it. */
  lost: number;
  /** Threads whose rules would disagree, so they wait for confirmation unassigned. */
  conflicts: number;
}

/** A summary of a reassignment preview for one customer; null for one not saved yet. */
export function previewCounts(
  affected: AffectedThread[],
  customerId: number | null,
): PreviewCounts {
  const id = customerId ?? UNSAVED_CUSTOMER;
  const counts: PreviewCounts = { gained: 0, lost: 0, conflicts: 0 };
  for (const { before, after } of affected) {
    const was = before.customer?.id === id;
    const is = after.customer?.id === id;
    if (is && !was) counts.gained += 1;
    if (was && !is) counts.lost += 1;
    if (after.conflict) counts.conflicts += 1;
  }
  return counts;
}

/**
 * Every category id after moving one up (-1) or down (+1) among those not archived. Archived
 * categories keep their order after the others. Null when the move goes past either end.
 */
export function movedOrder(categories: CategoryItem[], id: number, step: -1 | 1): number[] | null {
  const open = categories.filter((category) => !category.archived).map((category) => category.id);
  const from = open.indexOf(id);
  const to = from + step;
  if (from < 0 || to < 0 || to >= open.length) return null;
  [open[from], open[to]] = [open[to]!, open[from]!];
  const archived = categories.filter((category) => category.archived).map((c) => c.id);
  return [...open, ...archived];
}
