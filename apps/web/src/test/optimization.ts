import dayjs from 'dayjs';

import type { PendingAnnotation } from '@/api/annotations';
import type { BatchJob } from '@/api/batchJobs';
import type { Page } from '@/api/client';
import type { ConfigDiff, ConfigHistory, ConfigRef } from '@/api/configs';
import type { Comparison, EvalRun } from '@/api/evaluations';
import type { ExampleItem, ManagedExample } from '@/api/examples';
import type { MetricsTrend } from '@/api/metrics';
import type { Proposal } from '@/api/reprocess';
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
    disabled_at: null,
    disabled_by_id: null,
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
    filter_entry_id: null,
    revoked_by_id: null,
    revoked_at: null,
    revocation_note: null,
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

export function configRef(overrides: Partial<ConfigRef> = {}): ConfigRef {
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

export const CANDIDATE_REF = configRef({
  id: 2,
  content_hash: 'ffee00112233445566778899aabbccddeeff00112233445566778899aabbccdd',
  example_set_version_id: 2,
  created_by_id: 1,
  created_at: '2026-11-14T06:20:00Z',
});

export function evalRun(overrides: Partial<EvalRun> = {}): EvalRun {
  return {
    id: 81,
    effective_config_id: 1,
    example_set_version_id: 2,
    macro_f1: 0.8,
    ad_false_kill_rate: 0.05,
    parsing_pass_rate: 1,
    recall: { quote_new: 0.75, demo: 1 },
    confusion: { quote_new: { quote_new: 3, demo: 1 }, demo: { demo: 2 } },
    case_count: 6,
    created_at: '2026-11-15T03:00:00Z',
    ...overrides,
  };
}

/** Both runs on the candidate's set; nothing got worse but the sample is small. */
export function comparison(overrides: Partial<Comparison> = {}): Comparison {
  return {
    active: configRef(),
    candidate: CANDIDATE_REF,
    example_set_version_id: 2,
    baseline: evalRun(),
    proposed: evalRun({
      id: 82,
      effective_config_id: 2,
      macro_f1: 0.85,
      recall: { quote_new: 1, demo: 1 },
      confusion: { quote_new: { quote_new: 4 }, demo: { demo: 2 } },
    }),
    gate: {
      status: 'needs_signature',
      reasons: ['insufficient_cases'],
      comparable: true,
      sufficient: false,
    },
    case_counts: { quote_new: 4, demo: 2 },
    min_cases_per_category: 20,
    ...overrides,
  };
}

export function batchJob(overrides: Partial<BatchJob> = {}): BatchJob {
  return {
    id: 91,
    kind: 'eval',
    status: 'succeeded',
    estimated_count: 6,
    estimated_tokens: 9000,
    processed_count: 6,
    reason: 'completed',
    cancel_requested: false,
    started_at: '2026-11-15T03:00:00Z',
    finished_at: '2026-11-15T03:01:00Z',
    effective_config_id: 2,
    example_set_version_id: 2,
    eval_run_id: 82,
    created_by_id: 1,
    params: {},
    ...overrides,
  };
}

export function configHistory(overrides: Partial<ConfigHistory> = {}): ConfigHistory {
  return {
    entries: [
      {
        id: 5,
        action: 'activate',
        actor_id: 1,
        source: configRef({ id: 0, content_hash: '0011223344556677' }),
        target: configRef(),
        gate_status: 'needs_signature',
        reasons: ['insufficient_cases'],
        signature: 'Checked by hand.',
        created_at: '2026-11-10T03:00:00Z',
      },
    ],
    previous: [configRef({ id: 0, content_hash: '0011223344556677' })],
    ...overrides,
  };
}

export function managedExample(overrides: Partial<ManagedExample> = {}): ManagedExample {
  return { ...exampleItem(), in_active: true, in_candidate: true, ...overrides };
}

export function proposal(overrides: Partial<Proposal> = {}): Proposal {
  return {
    id: 101,
    thread_id: 7,
    thread_subject: 'Quote request',
    status: 'pending',
    effective_config_id: 1,
    diff: [
      { field: 'category', before: 'quote_extend', after: 'quote_new', locked: true },
      {
        field: 'summary_en',
        before: 'Wants a renewal.',
        after: 'Wants a new quote.',
        locked: false,
      },
    ],
    created_at: '2026-11-15T04:00:00Z',
    ...overrides,
  };
}

export function metricsTrend(): MetricsTrend {
  const week = (start: string, correction: number | null) => ({
    week_start: start,
    week_end: dayjs(start).add(7, 'day').format('YYYY-MM-DD'),
    visible: 40,
    corrected: 4,
    in_review: 2,
    low_confidence: 3,
    correction_rate: correction,
    review_rate: 0.05,
    low_confidence_share: 0.075,
  });
  return {
    weeks: [week('2026-11-02', 0.1), week('2026-11-09', null), week('2026-11-16', 0.025)],
    evaluations: [
      {
        id: 81,
        created_at: '2026-11-15T03:00:00Z',
        effective_config_id: 1,
        macro_f1: 0.8,
        ad_false_kill_rate: 0.05,
        case_count: 6,
        active: true,
      },
    ],
  };
}
