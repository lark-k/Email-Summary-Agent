import type { PendingAnnotation } from '@/api/annotations';
import type { Page } from '@/api/client';
import type { ConfigDiff, ConfigRef } from '@/api/configs';
import type { ExampleItem } from '@/api/examples';
import type { SuggestionDetail, SuggestionItem } from '@/api/suggestions';

import { annotation } from './annotations';

export const page = <T>(items: T[], total = items.length): Page<T> => ({
  items,
  total,
  page: 1,
  page_size: 20,
});

export function pendingAnnotation(overrides: Partial<PendingAnnotation> = {}): PendingAnnotation {
  return {
    ...annotation(),
    thread_subject: 'Quote request',
    thread_purpose: null,
    ...overrides,
  };
}

/** A category correction on a fresh thread and a priority one on a thread already used for evaluation. */
export const PENDING: PendingAnnotation[] = [
  pendingAnnotation(),
  pendingAnnotation({
    id: 32,
    thread_id: 8,
    stage: 'priority',
    field: 'priority',
    old_value: 'low',
    new_value: 'high',
    reason: '',
    thread_subject: 'Renewal due Friday',
    thread_purpose: 'eval_case',
  }),
];

export function exampleItem(overrides: Partial<ExampleItem> = {}): ExampleItem {
  return {
    id: 61,
    confirmation_id: 51,
    thread_id: 7,
    category: 'quote_new',
    subject: 'Quote request',
    text: 'We need 20 seats for a new team.',
    reason: { category: 'They add seats to a new team; this is not a renewal.' },
    redaction_policy: { version: 1 },
    content_hash: 'c0ffee',
    created_by_id: 1,
    created_at: '2026-11-12T05:00:00Z',
    ...overrides,
  };
}

export function suggestion(overrides: Partial<SuggestionItem> = {}): SuggestionItem {
  return {
    id: 71,
    kind: 'distinction',
    status: 'pending',
    proposal_hash: 'abc',
    payload: {
      categories: ['quote_extend', 'quote_new'],
      rule: 'Adding seats for a new team is a new quote.',
    },
    evidence: [],
    support_count: 3,
    window_start: '2026-11-01T00:00:00Z',
    window_end: '2026-11-14T00:00:00Z',
    created_at: '2026-11-14T02:00:00Z',
    refreshed_at: '2026-11-15T02:00:00Z',
    decided_by_id: null,
    decided_at: null,
    decision_note: null,
    accepted_payload: null,
    effective_config_id: null,
    ...overrides,
  };
}

export const SUGGESTIONS: SuggestionItem[] = [
  suggestion(),
  suggestion({
    id: 72,
    kind: 'domain_filter',
    payload: { target: 'domain', value: 'ads.example', action: 'block' },
    support_count: 2,
  }),
];

export const suggestionDetail = (item: SuggestionItem): SuggestionDetail => ({
  ...item,
  examples: [exampleItem()],
});

function configRef(overrides: Partial<ConfigRef> = {}): ConfigRef {
  return {
    id: 1,
    content_hash: 'a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90',
    example_set_version_id: 1,
    created_by_id: null,
    created_at: '2026-11-01T00:00:00Z',
    ...overrides,
  };
}

/** The candidate blocks a domain, renames a group and swaps one example for another. */
export function configDiff({ pending = true } = {}): ConfigDiff {
  const base = configRef();
  if (!pending) {
    return {
      base,
      target: base,
      changes: [],
      examples_added: [],
      examples_removed: [],
      examples_kept: 4,
    };
  }
  return {
    base,
    target: configRef({
      id: 2,
      content_hash: 'ffee00112233445566778899aabbccddeeff00112233445566778899aabbccdd',
      example_set_version_id: 2,
      created_by_id: 1,
      created_at: '2026-11-14T06:20:00Z',
    }),
    changes: [
      {
        path: ['filters', 'block', 'domain'],
        kind: 'changed',
        before: ['spam.example'],
        after: ['spam.example', 'ads.example'],
      },
      { path: ['groups', 'Sales', 'name'], kind: 'changed', before: 'Sales', after: 'Sales EMEA' },
      { path: ['example_set_version_id'], kind: 'changed', before: 1, after: 2 },
    ],
    examples_added: [{ example_id: 61, example: exampleItem() }],
    examples_removed: [{ example_id: 58, example: null }],
    examples_kept: 4,
  };
}
