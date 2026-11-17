import { describe, expect, it } from 'vitest';

import { CATEGORIES, generalSettings } from '@/test/settings';

import {
  categoryState,
  cleanDomain,
  codeOf,
  formValuesOf,
  generalChanges,
  isDomain,
  isEmail,
  movedOrder,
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
