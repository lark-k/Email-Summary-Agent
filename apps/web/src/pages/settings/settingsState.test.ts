import { describe, expect, it } from 'vitest';

import { CATEGORIES, generalSettings } from '@/test/settings';
import { customerItem } from '@/test/threads';

import {
  addCustomerSearch,
  categoryState,
  cleanDomain,
  codeOf,
  customerChanges,
  customerInputOf,
  customerValuesOf,
  formValuesOf,
  generalChanges,
  isDomain,
  isEmail,
  movedOrder,
  previewCounts,
  readSection,
  sectionSearch,
  timeOf,
  uniqueValues,
} from './settingsState';

describe('settings sections', () => {
  it('reads the section from the URL and falls back to general', () => {
    expect(readSection(new URLSearchParams('section=filters'))).toBe('filters');
    expect(readSection(new URLSearchParams('section=nope'))).toBe('general');
    expect(readSection(new URLSearchParams())).toBe('general');
  });

  it('keeps the default section out of the URL', () => {
    expect(sectionSearch('general')).toBe('');
    expect(sectionSearch('recipients')).toBe('?section=recipients');
    expect(readSection(new URLSearchParams('section=categories'))).toBe('categories');
  });
});

describe('categories', () => {
  it('tells whether a category is in use from the working copy and the active catalog', () => {
    expect(CATEGORIES.map((category) => [category.code, categoryState(category)])).toEqual([
      ['quote_extend', 'active'],
      ['inquiry', 'active'],
      ['renewal_2', 'pending'],
      ['demo', 'archiving'],
      ['unclassified', 'active'],
      ['legacy', 'archived'],
    ]);
  });

  it('suggests a code the API accepts from the English name', () => {
    expect(codeOf('Contract Renewal')).toBe('contract_renewal');
    expect(codeOf('Quote( Extend)')).toBe('quote_extend');
    expect(codeOf('  2nd-line Support! ')).toBe('nd_line_support');
    expect(codeOf('合同')).toBe('');
    expect(codeOf('a'.repeat(80))).toHaveLength(64);
  });

  it('moves a category among those not archived and keeps archived ones last', () => {
    expect(movedOrder(CATEGORIES, 2, 1)).toEqual([1, 3, 2, 6, 4, 5]);
    expect(movedOrder(CATEGORIES, 6, -1)).toEqual([1, 2, 6, 3, 4, 5]);
    expect(movedOrder(CATEGORIES, 1, -1)).toBeNull();
    expect(movedOrder(CATEGORIES, 6, 1)).toBeNull();
    expect(movedOrder(CATEGORIES, 4, -1)).toBeNull();
  });
});

describe('values', () => {
  it('cleans and checks domains as the API stores them', () => {
    expect(cleanDomain('  @Example.COM ')).toBe('example.com');
    expect(isDomain('@mail.example.co.uk')).toBe(true);
    expect(isDomain('example')).toBe(false);
    expect(isDomain('exa mple.com')).toBe(false);
    expect(isDomain('-bad.example.com')).toBe(false);
  });

  it('checks email addresses, including their domain', () => {
    expect(isEmail(' Ops@Example.com ')).toBe(true);
    expect(isEmail('ops@example')).toBe(false);
    expect(isEmail('ops example.com')).toBe(false);
  });

  it('drops blanks and repeats after cleaning, in their first order', () => {
    expect(uniqueValues(['B.com', 'a.com', ' b.com', ''], cleanDomain)).toEqual(['b.com', 'a.com']);
  });
});

describe('general changes', () => {
  const current = generalSettings();

  it('is empty for the saved values', () => {
    expect(generalChanges(current, formValuesOf(current))).toEqual({});
  });

  it('lists only the fields that differ, as the API takes them', () => {
    expect(
      generalChanges(current, {
        ...formValuesOf(current),
        company_domains: ['Example.com', 'corp.example.com', 'example.com'],
        digest_send_time: timeOf('18:05:00'),
        log_retention_days: 30,
      }),
    ).toEqual({
      company_domains: ['example.com', 'corp.example.com'],
      digest_send_time: '18:05:00',
      log_retention_days: 30,
    });
  });

  it('treats fields the form has not registered, or left empty, as unchanged', () => {
    expect(generalChanges(current, {})).toEqual({});
    expect(generalChanges(current, { body_retention_days: null })).toEqual({});
  });

  it('parses the send time without seconds', () => {
    expect(timeOf('07:45:00').format('HH:mm:ss')).toBe('07:45:00');
  });
});

describe('customers', () => {
  const northwind = customerItem({ emails: ['ada@gmail.com'] });
  const unassigned = { customer: null, source: null, conflict: false, candidates: [] };
  const assigned = (id: number, name: string) => ({
    customer: { id, name },
    source: 'domain' as const,
    conflict: false,
    candidates: [],
  });

  it('cleans the form as the API takes it', () => {
    expect(
      customerInputOf({
        name: '  Contoso ',
        key_customer: true,
        domains: ['@Contoso.com', 'contoso.com', ''],
        emails: [' Ada@Gmail.com '],
      }),
    ).toEqual({
      name: 'Contoso',
      key_customer: true,
      domains: ['contoso.com'],
      emails: ['ada@gmail.com'],
    });
  });

  it('separates details from rules, and ignores the order of rules', () => {
    const same = customerInputOf(customerValuesOf(northwind));
    expect(customerChanges(northwind, same)).toEqual({ details: {}, rules: {} });
    expect(
      customerChanges(northwind, {
        ...same,
        name: 'Northwind',
        domains: ['northwind.cn', 'northwind.example'],
      }),
    ).toEqual({
      details: { name: 'Northwind' },
      rules: { domains: ['northwind.cn', 'northwind.example'] },
    });
    expect(customerChanges(northwind, { ...same, key_customer: false, emails: [] })).toEqual({
      details: { key_customer: false },
      rules: { emails: [] },
    });
  });

  it('treats everything a new customer sets as a change', () => {
    expect(
      customerChanges(null, { name: 'Contoso', key_customer: false, domains: [], emails: [] }),
    ).toEqual({ details: { name: 'Contoso' }, rules: {} });
    expect(
      customerChanges(null, {
        name: 'Contoso',
        key_customer: true,
        domains: ['contoso.com'],
        emails: [],
      }).rules,
    ).toEqual({ domains: ['contoso.com'] });
  });

  it('starts a new customer from a suggested name', () => {
    expect(customerValuesOf(null, 'Globex')).toEqual({
      name: 'Globex',
      key_customer: false,
      domains: [],
      emails: [],
    });
    expect(addCustomerSearch('Globex & Co')).toBe('?section=customers&add=Globex+%26+Co');
  });

  it('counts what a preview moves, for a saved customer or one not saved yet', () => {
    const conflict = {
      customer: null,
      source: null,
      conflict: true,
      candidates: [{ id: 1, name: 'Northwind Traders' }],
    };
    const affected = [
      { id: 1, subject: 'A', before: unassigned, after: assigned(1, 'Northwind Traders') },
      { id: 2, subject: 'B', before: assigned(1, 'Northwind Traders'), after: conflict },
      { id: 3, subject: 'C', before: assigned(2, 'Fabrikam'), after: assigned(1, 'Northwind') },
    ];
    expect(previewCounts(affected, 1)).toEqual({ gained: 2, lost: 1, conflicts: 1 });
    expect(
      previewCounts(
        [{ id: 4, subject: null, before: unassigned, after: assigned(0, 'Contoso') }],
        null,
      ),
    ).toEqual({ gained: 1, lost: 0, conflicts: 0 });
  });
});
