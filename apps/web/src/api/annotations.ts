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
export type AnnotationField = MessageField | ThreadField;
export type AnnotationAction = 'accept' | 'correct';

export const ANNOTATION_STAGES: Record<AnnotationField, AnnotationStage> = {
  group_ids: 'parsing',
  sender_kind: 'parsing',
  cleaned_body: 'parsing',
  customer: 'parsing',
  exclusion: 'filtering',
  is_marketing: 'filtering',
  category: 'classification',
  needs_reply: 'classification',
  summary_en: 'summary',
  summary_zh: 'summary',
  ask: 'summary',
  priority: 'priority',
};

export const MAX_REASON = 1000;

export type Purpose = 'example' | 'eval_case';
export const PURPOSES: readonly Purpose[] = ['example', 'eval_case'];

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
  reason: string;
  created_by_id: number;
  created_at: string;
  /** Only an active annotation overrides the result; a newer one supersedes it. */
  status: 'active' | 'superseded' | 'revoked';
  confirmation_status: 'pending' | 'confirmed';
  purpose: Purpose | null;
  supersedes_id: number | null;
  revoked_by_id: number | null;
  revoked_at: string | null;
  effective_config_id: number | null;
}

export interface ConfirmationItem {
  id: number;
  annotation_id: number;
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
  /** A confirmation joins the purpose the thread's confirmed annotations already serve. */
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
  expectedUpdatedAt?: string;
  messageId?: number;
  reason: string;
}

/** The API's largest page; a thread has far fewer annotations. */
const PAGE_SIZE = 100;

export const annotationKeys = {
  all: ['annotations'] as const,
  thread: (threadId: number) => ['annotations', 'thread', threadId] as const,
  pending: (params: PendingParams) => ['annotations', 'pending', params] as const,
};

/** Every annotation of a thread, newest first, superseded and revoked ones included. */
export function useAnnotations(threadId: number) {
  return useQuery({
    queryKey: annotationKeys.thread(threadId),
    queryFn: ({ signal }) =>
      api.get<Page<AnnotationItem>>(`/api/threads/${threadId}/annotations`, {
        query: { page_size: PAGE_SIZE },
        signal,
      }),
    select: (page) => page.items,
  });
}

/** An annotation changes the thread's results, so every view of threads and digests reloads. */
function useRefreshResults(threadId: number) {
  const client = useQueryClient();
  return () =>
    Promise.all(
      [
        annotationKeys.thread(threadId),
        [...annotationKeys.all, 'pending'],
        threadKeys.all,
        ['metrics'],
        ['overview'],
        digestKeys.all,
        exclusionKeys.all,
      ].map((queryKey) => client.invalidateQueries({ queryKey })),
    );
}

/** A review locks the field. Only a correction replaces the current value. */
export function useAnnotate(threadId: number) {
  const refresh = useRefreshResults(threadId);
  return useMutation({
    mutationFn: ({ field, value, action, expectedUpdatedAt, messageId, reason }: AnnotationInput) =>
      api.post<AnnotationItem>(`/api/threads/${threadId}/annotations`, {
        stage: ANNOTATION_STAGES[field],
        field,
        value,
        action,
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

/** Restores the result the annotation replaced. */
export function useRevokeAnnotation(threadId: number) {
  const refresh = useRefreshResults(threadId);
  return useMutation({
    mutationFn: (annotationId: number) =>
      api.post<AnnotationItem>(`/api/annotations/${annotationId}/revoke`),
    onSuccess: refresh,
  });
}

function useRefreshAnnotations(threadId: number) {
  const client = useQueryClient();
  return () => client.invalidateQueries({ queryKey: annotationKeys.thread(threadId) });
}

/**
 * Without a purpose, the thread keeps the purpose of its confirmed annotations, or gets one
 * by a stable hash stratified by category.
 */
export function useConfirmAnnotation(threadId: number) {
  const refresh = useRefreshAnnotations(threadId);
  return useMutation({
    mutationFn: ({ annotationId, purpose }: { annotationId: number; purpose?: Purpose }) =>
      api.post<ConfirmationItem>(
        `/api/annotations/${annotationId}/confirm`,
        purpose ? { purpose } : undefined,
      ),
    onSettled: refresh,
    meta: { silent: true },
  });
}

/** Moves every confirmed annotation of the thread to the other purpose. */
export function useChangePurpose(threadId: number) {
  const refresh = useRefreshAnnotations(threadId);
  return useMutation({
    mutationFn: ({ annotationId, purpose }: { annotationId: number; purpose: Purpose }) =>
      api.put<{ confirmations: ConfirmationItem[] }>(`/api/annotations/${annotationId}/purpose`, {
        purpose,
      }),
    onSuccess: refresh,
    meta: { silent: true },
  });
}

/** A confirmation refused because a near-identical thread already serves the other purpose. */
export interface DuplicateConflict {
  match: 'message_id' | 'gmail_thread_id' | 'body_fingerprint' | 'near_duplicate' | 'same_thread';
  annotation_id: number;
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

/**
 * Confirms annotations of any threads one by one, so a refused one does not stop the rest.
 * New examples change the candidate configuration, which reloads too.
 */
export function useConfirmMany() {
  const client = useQueryClient();
  const confirm = useMutation({
    mutationFn: ({ annotationId, purpose }: { annotationId: number; purpose?: Purpose }) =>
      api.post<ConfirmationItem>(
        `/api/annotations/${annotationId}/confirm`,
        purpose ? { purpose } : undefined,
      ),
    meta: { silent: true },
  });
  return async (annotationIds: number[], purpose?: Purpose) => {
    const confirmed: ConfirmationItem[] = [];
    const errors: unknown[] = [];
    for (const annotationId of annotationIds) {
      try {
        confirmed.push(await confirm.mutateAsync({ annotationId, purpose }));
      } catch (error) {
        errors.push(error);
      }
    }
    await Promise.all(
      [annotationKeys.all, configKeys.all].map((queryKey) =>
        client.invalidateQueries({ queryKey }),
      ),
    );
    return { confirmed, errors };
  };
}

export function useWithdrawConfirmation(threadId: number) {
  const refresh = useRefreshAnnotations(threadId);
  return useMutation({
    mutationFn: (annotationId: number) =>
      api.post<ConfirmationItem>(`/api/annotations/${annotationId}/unconfirm`),
    onSuccess: refresh,
  });
}
