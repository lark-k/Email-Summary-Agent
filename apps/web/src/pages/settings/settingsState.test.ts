import { describe, expect, it } from 'vitest';

import { generalSettings } from '@/test/settings';

import {
  cleanDomain,
  formValuesOf,
  generalChanges,
  isDomain,
  isEmail,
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
