import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { Page } from './client';
import { api } from './client';
import type { ThreadAssignment } from './customers';
import type { CustomerFilter, GroupInfo, Priority } from './overview';
import { customerQuery } from './overview';

export type ThreadStatus = 'new' | 'in_progress' | 'replied' | 'reopened';

export const THREAD_STATUSES: readonly ThreadStatus[] = [
  'new',
  'in_progress',
  'reopened',
  'replied',
];

export type ThreadSort = 'last_customer_message_at' | 'priority' | 'confidence';
export type SortOrder = 'asc' | 'desc';

export type SenderKind = 'customer' | 'internal';
export type ExclusionKind = 'marketing' | 'system_notification';
export type ResultSource = 'live' | 'reprocess' | 'annotation_override';

export const LICENSE_INTENTS = ['activation', 'reset', 'trial', 'renew', 'unclassified'] as const;
export const LICENSE_STATUSES = [
  'review',
  'pending',
  'dispatched',
  'not_dispatched',
  'failed',
] as const;
export type LicenseIntent = (typeof LICENSE_INTENTS)[number];
export type LicenseStatus = (typeof LICENSE_STATUSES)[number];

export interface LicenseInfo {
  agent?: {
    ticket: string;
    state:
      | 'review'
      | 'diagnosed'
      | 'staged'
      | 'confirmed'
      | 'executed'
      | 'rejected'
      | 'expired'
      | 'duplicate'
      | 'failed';
  } | null;
  retrying?: boolean;
  intent: LicenseIntent | null;
  status: LicenseStatus;
  message_id: number;
  effective_config_id: number;
  provider: string | null;
  model: string | null;
  scores: Record<LicenseIntent, number> | null;
  pairs: Record<string, number> | null;
  specialists: Record<string, number> | null;
  reasons: string[];
  task_id: number | null;
  reviewed: boolean;
}

export interface ThreadSummary {
  id: number;
  subject: string | null;
  /** Named by the model, else the sender of the latest kept customer mail. */
  customer: string | null;
  /** The customer from manual choice or the rules; independent of `customer`. */
  assignment: ThreadAssignment;
  /** The name the model gave; only a suggestion, it never decides `assignment`. */
  suggestion: string | null;
  groups: GroupInfo[];
  category: string;
  category_name: string;
  priority: Priority;
  status: ThreadStatus;
  /** Not classified yet. */
  pending: boolean;
  needs_review: boolean;
  confidence: number | null;
  /** Visible classifier choices, highest probability first. */
  category_scores: CategoryScore[];
  platform?: {
    fit: number;
    provider: string;
    model: string;
    automatic: boolean;
    reasons: string[];
    coordinated?: boolean;
    original_code?: string | null;
  } | null;
  license?: LicenseInfo | null;
  summary_en: string | null;
  summary_zh: string | null;
  last_customer_message_at: string | null;
  last_message_at: string | null;
  message_count: number;
}

export interface ExclusionInfo {
  kind: ExclusionKind;
  rule: string;
  detail: string | null;
  source: ResultSource;
}

export interface MessageDetail {
  id: number;
  rfc_message_id: string | null;
  subject: string | null;
  from_address: string | null;
  from_name: string | null;
  to_addresses: string[];
  cc_addresses: string[];
  sender_kind: SenderKind | null;
  sent_at: string | null;
  internal_date: string;
  /** The original text and what cleaning kept; null once retention removed them. */
  body_text: string | null;
  cleaned_body: string | null;
  signature: string | null;
  locked_fields: string[];
  result_source: ResultSource;
  attachment_names: string[];
  groups: GroupInfo[];
  exclusion: ExclusionInfo | null;
}

/** One retrieved example the prompt used. */
export interface ExampleUsed {
  example_id?: number;
  example_set_version_id?: number;
  method?: string;
  score?: number;
  category?: string;
  category_name?: string;
  subject?: string | null;
  [key: string]: unknown;
}

export interface CategoryScore {
  code: string;
  probability: number;
}

export interface ClassificationDetail {
  confidence: number | null;
  is_marketing: boolean | null;
  customer: string | null;
  ask: string | null;
  signals: string[];
  review_reasons: string[];
  source: ResultSource;
  locked_fields: string[];
  effective_config_hash: string | null;
  effective_config_id: number | null;
  examples_used: ExampleUsed[];
  updated_at: string;
}

export interface ThreadDetail extends ThreadSummary {
  quality_sample: boolean;
  claimed_at: string | null;
  first_message_at: string | null;
  /** The stored model output; null until the thread is classified. */
  classification: ClassificationDetail | null;
  /** Oldest first, excluded mail included. */
  messages: MessageDetail[];
}

export interface ThreadListParams {
  groupId?: number;
  customer?: CustomerFilter;
  categories?: readonly string[];
  priorities?: readonly Priority[];
  statuses?: readonly ThreadStatus[];
  licenseStatus?: LicenseStatus;
  licenseIntent?: LicenseIntent;
  needsReview?: boolean;
  keyCustomers?: boolean;
  /** Local business days, both included. */
  dateFrom?: string;
  dateTo?: string;
  /** Subject, sender or summary. Blank means the list is not searched. */
  q?: string;
  sort?: ThreadSort;
  order?: SortOrder;
  page?: number;
  pageSize?: number;
}

export const threadKeys = {
  all: ['threads'] as const,
  list: (params: ThreadListParams) => ['threads', 'list', params] as const,
  detail: (id: number) => ['threads', 'detail', id] as const,
};

/** A page of threads; the previous page stays on screen while the next loads. */
export function useThreads(params: ThreadListParams) {
  return useQuery({
    queryKey: threadKeys.list(params),
    queryFn: ({ signal }) =>
      api.get<Page<ThreadSummary>>('/api/threads', {
        query: {
          group_id: params.groupId,
          ...customerQuery(params.customer),
          category: params.categories,
          priority: params.priorities,
          status: params.statuses,
          license_status: params.licenseStatus,
          license_intent: params.licenseIntent,
          needs_review: params.needsReview || undefined,
          key_customers: params.keyCustomers || undefined,
          date_from: params.dateFrom,
          date_to: params.dateTo,
          q: params.q?.trim() || undefined,
          sort: params.sort,
          order: params.order,
          page: params.page,
          page_size: params.pageSize,
        },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}

export function useThread(id: number | undefined) {
  return useQuery({
    queryKey: threadKeys.detail(id ?? 0),
    queryFn: ({ signal }) => api.get<ThreadDetail>(`/api/threads/${id}`, { signal }),
    enabled: id !== undefined,
    refetchInterval: ({ state }) => {
      const info = state.data?.license;
      return info &&
        (info.retrying ||
          (info.status === 'pending' && import.meta.env.VITE_LICENSE_AGENT_CONSOLE_URL) ||
          info.agent?.state === 'staged' ||
          info.agent?.state === 'confirmed')
        ? 15000
        : false;
    },
  });
}

export function useLicenseReview(id: number, messageId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (intent: LicenseIntent) =>
      api.put<ThreadDetail>(`/api/threads/${id}/license`, { message_id: messageId, intent }),
    onSuccess: (detail) => client.setQueryData(threadKeys.detail(id), detail),
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: threadKeys.all }),
        client.invalidateQueries({ queryKey: ['metrics'] }),
      ]),
  });
}
