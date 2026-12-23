import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { Page } from './client';
import { api, isApiError } from './client';
import { configKeys } from './configs';
import { digestKeys } from './digests';
import { exclusionKeys } from './exclusions';
import { threadKeys } from './threads';

export type AnnotationStage = 'parsing' | 'filtering' | 'classification' | 'summary' | 'priority';

/** Fields of one message; the others belong to the thread's classification. */
export const MESSAGE_FIELDS = ['sender_kind', 'group_ids', 'cleaned_body', 'exclusion'] as const;
export const THREAD_FIELDS = [
  'category',
  'priority',
  'needs_reply',
  'customer',
  'is_marketing',
  'summary_en',
  'summary_zh',
  'ask',
] as const;
export type MessageField = (typeof MESSAGE_FIELDS)[number];
export type ThreadField = (typeof THREAD_FIELDS)[number];
export type AnnotationField = MessageField | ThreadField | 'business_label';
export type AnnotationAction = 'accept' | 'correct';

export const ANNOTATION_STAGES: Record<AnnotationField, AnnotationStage> = {
  group_ids: 'parsing',
  sender_kind: 'parsing',
  cleaned_body: 'parsing',
  customer: 'parsing',
  exclusion: 'filtering',
  is_marketing: 'filtering',
  category: 'classification',
  business_label: 'classification',
  needs_reply: 'classification',
  summary_en: 'summary',
  summary_zh: 'summary',
  ask: 'summary',
  priority: 'priority',
};

export const MAX_REASON = 1000;

export const PURPOSES = ['train', 'eval'] as const;
export type Purpose = (typeof PURPOSES)[number];

export const REVIEW_STATUSES = ['unlabeled', 'labeled', 'disputed', 'reviewed'] as const;
export type ReviewStatus = (typeof REVIEW_STATUSES)[number];

export type BusinessLine = 'platform' | 'license';
export type ResultCounts = Record<BusinessLine | 'unlabeled' | 'disputed', number>;

export interface LabelPrediction {
  code: string;
  scores: Record<string, number>;
  unit: 'probability' | 'decision';
}

export interface LabelConversation {
  subject: string | null;
  messages: {
    id: number;
    internal_date: string;
    sender_kind: 'customer' | 'internal' | null;
    from_name?: string | null;
    cleaned_body: string | null;
  }[];
  predictions: Record<BusinessLine, LabelPrediction | null>;
}

export interface LabelThread {
  id: number;
  subject: string | null;
  last_customer_message_at: string | null;
  review_status: ReviewStatus;
  business_line: BusinessLine | null;
}

interface LabelThreadPage extends Page<LabelThread> {
  result_counts: ResultCounts;
}

export interface AnnotationItem {
  id: number;
  thread_id: number;
  /** Set for message fields. */
  message_id: number | null;
  stage: AnnotationStage;
  field: AnnotationField;
  action: AnnotationAction;
  old_value: unknown;
  new_value: unknown;
  is_license?: boolean | null;
  license_label?: string | null;
  platform_label?: string | null;
  subtype?: string | null;
  created_by_name?: string | null;
  review_status?: ReviewStatus;
  is_final?: boolean;
  reviewed_by_id?: number | null;
  reviewed_at?: string | null;
  reason: string;
  created_by_id: number;
  created_at: string;
  /** An active revision is one person's current choice. */
  status: 'active' | 'superseded' | 'revoked';
  confirmation_status: 'pending' | 'confirmed';
  purpose: Purpose | null;
  thread_purpose?: Purpose | null;
  supersedes_id: number | null;
  revoked_by_id: number | null;
  revoked_at: string | null;
  effective_config_id: number | null;
}

export interface ConfirmationItem {
  id: number;
  annotation_id: number;
  group_id: number | null;
  purpose: Purpose;
  category: string;
  active: boolean;
  confirmed_by_id: number;
  confirmed_at: string;
  supersedes_id: number | null;
  invalidated_by_id: number | null;
  invalidated_at: string | null;
  invalidated_reason: string | null;
}

/** An active annotation that waits for an admin to confirm its purpose. */
export interface PendingAnnotation extends AnnotationItem {
  thread_subject: string | null;
  /** Historical assignment remains binding after a withdrawal. */
  thread_purpose: Purpose | null;
}

export interface PendingParams {
  stage?: AnnotationStage;
  page?: number;
  pageSize?: number;
}

export interface AnnotationInput {
  field: AnnotationField;
  value: unknown;
  action?: AnnotationAction;
  isLicense?: boolean;
  expectedUpdatedAt?: string;
  messageId?: number;
  reason: string;
}

/** The API's largest page. */
const PAGE_SIZE = 100;
const LABEL_REFRESH_MS = 15_000;
export const LABEL_PAGE_SIZE = 8;

export const annotationKeys = {
  all: ['annotations'] as const,
  datasets: ['annotations', 'datasets'] as const,
  thread: (threadId: number) => ['annotations', 'thread', threadId] as const,
  pending: (params: PendingParams) => ['annotations', 'pending', params] as const,
};

export function useLabelThreads(
  q: string,
  status: ReviewStatus | undefined,
  page: number,
  business_line?: BusinessLine,
) {
  return useQuery({
    queryKey: [...annotationKeys.all, 'labels', { q, status, page, business_line }],
    refetchInterval: LABEL_REFRESH_MS,
    queryFn: ({ signal }) =>
      api.get<LabelThreadPage>('/api/annotations/threads', {
        query: { q: q || undefined, status, business_line, page, page_size: LABEL_PAGE_SIZE },
        signal,
      }),
  });
}

export function useLabelConversation(id: number) {
  return useQuery({
    queryKey: [...annotationKeys.thread(id), 'conversation'],
    queryFn: ({ signal }) =>
      api.get<LabelConversation>(`/api/annotations/threads/${id}`, { signal }),
    refetchInterval: LABEL_REFRESH_MS,
  });
}

/** Load all revisions so a long history never hides another person's choice. */
export function useAnnotations(threadId: number, view: 'corrections' | 'labels' = 'corrections') {
  return useQuery({
    queryKey: [...annotationKeys.thread(threadId), view],
    queryFn: async ({ signal }) => {
      const rows: AnnotationItem[] = [];
      for (let page = 1; ; page++) {
        const result = await api.get<Page<AnnotationItem>>(`/api/threads/${threadId}/annotations`, {
          query: { page_size: PAGE_SIZE, page, view },
          signal,
        });
        rows.push(...result.items);
        if (!result.items.length || rows.length >= result.total) return rows;
      }
    },
    refetchInterval: view === 'labels' ? LABEL_REFRESH_MS : false,
  });
}

/** An annotation changes the thread's results, so every view of threads and digests reloads. */
function useRefreshResults(threadId: number) {
  const client = useQueryClient();
  return (result?: AnnotationItem) => {
    const keys =
      result?.field === 'business_label'
        ? [
            [...annotationKeys.all, 'labels'],
            [...annotationKeys.all, 'pending'],
          ]
        : [
            [...annotationKeys.all, 'pending'],
            threadKeys.all,
            ['metrics'],
            ['overview'],
            digestKeys.all,
            exclusionKeys.all,
          ];
    return Promise.all(
      [annotationKeys.thread(threadId), annotationKeys.datasets, ...keys].map((queryKey) =>
        client.invalidateQueries({ queryKey }),
      ),
    );
  };
}

/** Submit one user's choice. Only resolved field corrections override the current value. */
export function useAnnotate(threadId: number) {
  const refresh = useRefreshResults(threadId);
  return useMutation({
    mutationFn: ({
      field,
      value,
      action,
      isLicense,
      expectedUpdatedAt,
      messageId,
      reason,
    }: AnnotationInput) =>
      api.post<AnnotationItem>(`/api/threads/${threadId}/annotations`, {
        stage: ANNOTATION_STAGES[field],
        field,
        value,
        action,
        is_license: isLicense,
        expected_updated_at: expectedUpdatedAt,
        message_id: messageId,
        reason,
      }),
    onSuccess: refresh,
    onError: (error) => {
      if (isApiError(error) && error.details.some((d) => d.code === 'category_review_stale')) {
        return refresh();
      }
    },
    meta: { silent: true },
  });
}

export function useAdjudicateAnnotation(threadId: number, onDecided?: () => void) {
  const refresh = useRefreshResults(threadId);
  return useMutation({
    mutationFn: (annotationId: number) =>
      api.post<AnnotationItem>(`/api/annotations/${annotationId}/adjudicate`),
    // The refreshed queue can immediately remove the last item on this page.
    onSuccess: onDecided,
    onSettled: refresh,
  });
}

/** Recompute the decision from the remaining authors. */
export function useRevokeAnnotation(threadId: number) {
  const refresh = useRefreshResults(threadId);
  return useMutation({
    mutationFn: (annotationId: number) =>
      api.post<AnnotationItem>(`/api/annotations/${annotationId}/revoke`),
    onSuccess: refresh,
  });
}

function useRefreshAnnotations() {
  const client = useQueryClient();
  return () =>
    Promise.all(
      [annotationKeys.all, configKeys.all].map((queryKey) =>
        client.invalidateQueries({ queryKey }),
      ),
    );
}

/** The server groups and assigns the whole selection in one transaction. */
export function useConfirmAnnotations() {
  const refresh = useRefreshAnnotations();
  return useMutation({
    mutationFn: async ({ ids, purpose }: { ids: number[]; purpose?: Purpose }) =>
      ids.length === 1
        ? [
            await api.post<ConfirmationItem>(
              `/api/annotations/${ids[0]}/confirm`,
              purpose ? { purpose } : undefined,
            ),
          ]
        : api.post<ConfirmationItem[]>('/api/annotations/confirm-batch', {
            annotation_ids: ids,
            purpose,
          }),
    onSettled: refresh,
    meta: { silent: true },
  });
}

/** A confirmation refused because a near-identical thread already serves the other purpose. */
export interface DuplicateConflict {
  match:
    | 'message_id'
    | 'gmail_thread_id'
    | 'body_fingerprint'
    | 'near_duplicate'
    | 'same_thread'
    | 'message_fingerprint'
    | 'same_template';
  annotation_id: number | null;
  purpose: Purpose;
}

export function duplicateConflictOf(error: unknown): DuplicateConflict | null {
  if (!isApiError(error)) return null;
  const detail = error.details.find((item) => item.code === 'cross_purpose_duplicate');
  return detail ? (detail as unknown as DuplicateConflict) : null;
}

/** Annotations awaiting a purpose across all threads, newest first. */
export function usePendingAnnotations(params: PendingParams) {
  return useQuery({
    queryKey: annotationKeys.pending(params),
    queryFn: ({ signal }) =>
      api.get<Page<PendingAnnotation>>('/api/annotations/pending', {
        query: { stage: params.stage, page: params.page, page_size: params.pageSize },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}

export function useWithdrawConfirmation() {
  const refresh = useRefreshAnnotations();
  return useMutation({
    mutationFn: (annotationId: number) =>
      api.post<ConfirmationItem>(`/api/annotations/${annotationId}/unconfirm`),
    onSuccess: refresh,
  });
}
