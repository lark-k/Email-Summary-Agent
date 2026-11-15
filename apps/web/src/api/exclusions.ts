import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { Page } from './client';
import { api } from './client';
import { configKeys } from './configs';
import { digestKeys } from './digests';
import type { GroupInfo } from './overview';
import { settingsKeys } from './settings';
import type { ExclusionKind, ResultSource } from './threads';
import { threadKeys } from './threads';

export const EXCLUSION_KINDS: readonly ExclusionKind[] = ['marketing', 'system_notification'];

export interface ExcludedMessage {
  id: number;
  thread_id: number | null;
  subject: string | null;
  from_address: string | null;
  from_name: string | null;
  internal_date: string;
  groups: GroupInfo[];
}

export interface ExclusionItem {
  id: number;
  kind: ExclusionKind;
  /** A filter rule code, e.g. `blocked_domain`. */
  rule: string;
  /** What the rule matched, e.g. `domain: ads.example`. */
  detail: string | null;
  source: ResultSource;
  created_at: string;
  message: ExcludedMessage;
}

export type AllowTarget = 'sender' | 'domain';

export interface RestoreResult {
  message_ids: number[];
  thread_ids: number[];
}

export interface AllowResult extends RestoreResult {
  entry: { id: number; target: AllowTarget; value: string; created_at: string };
  /** False when the entry was already on the allow list. */
  created: boolean;
}

export interface ExclusionParams {
  kind?: ExclusionKind;
  groupId?: number;
  /** Local business days, both included. */
  dateFrom?: string;
  dateTo?: string;
  page?: number;
  pageSize?: number;
}

export const exclusionKeys = {
  all: ['exclusions'] as const,
  list: (params: ExclusionParams) => ['exclusions', 'list', params] as const,
};

/** Excluded mail, latest first; the previous page stays on screen while the next loads. */
export function useExclusions(params: ExclusionParams) {
  return useQuery({
    queryKey: exclusionKeys.list(params),
    queryFn: ({ signal }) =>
      api.get<Page<ExclusionItem>>('/api/exclusions', {
        query: {
          kind: params.kind,
          group_id: params.groupId,
          date_from: params.dateFrom,
          date_to: params.dateTo,
          page: params.page,
          page_size: params.pageSize,
        },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}

/** Restored mail joins its thread again, so every view that counts it is refreshed. */
function useRefreshAfterRestore() {
  const client = useQueryClient();
  return () =>
    Promise.all(
      [exclusionKeys.all, threadKeys.all, digestKeys.all, ['overview']].map((queryKey) =>
        client.invalidateQueries({ queryKey }),
      ),
    );
}

/** Keeps the mail after all; it is cleaned now and classified on the next run. */
export function useRestoreExclusion() {
  const refresh = useRefreshAfterRestore();
  return useMutation({
    mutationFn: (id: number) => api.post<RestoreResult>(`/api/exclusions/${id}/restore`),
    onSuccess: refresh,
  });
}

/** Allow-lists the sender or their domain and restores this message. */
export function useAllowSender() {
  const client = useQueryClient();
  const refresh = useRefreshAfterRestore();
  return useMutation({
    mutationFn: ({ id, target }: { id: number; target: AllowTarget }) =>
      api.post<AllowResult>(`/api/exclusions/${id}/allow`, { target }),
    onSuccess: () =>
      Promise.all([
        refresh(),
        client.invalidateQueries({ queryKey: settingsKeys.filters }),
        client.invalidateQueries({ queryKey: configKeys.status }),
      ]),
  });
}
