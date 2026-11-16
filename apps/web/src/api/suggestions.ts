import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { Page } from './client';
import { api } from './client';
import { configKeys } from './configs';
import type { ExampleItem } from './examples';

export const SUGGESTION_KINDS = [
  'domain_filter',
  'category_hint',
  'cleaning_rule',
  'distinction',
] as const;
export type SuggestionKind = (typeof SUGGESTION_KINDS)[number];

export const SUGGESTION_STATUSES = ['pending', 'accepted', 'rejected', 'revoked', 'stale'] as const;
export type SuggestionStatus = (typeof SUGGESTION_STATUSES)[number];

/** What a suggestion proposes; the shape follows its kind. */
export type SuggestionPayload =
  | { target: 'domain'; value: string; action: 'block' | 'allow' }
  | { target: 'sender' | 'domain'; value: string; category: string }
  | { literal: string }
  | { categories: [string, string]; rule: string };

export interface SuggestionEvidence {
  annotation_id: number;
  confirmation_id: number;
  thread_id: number;
  example_id: number | null;
}

export interface SuggestionItem {
  id: number;
  kind: SuggestionKind;
  status: SuggestionStatus;
  proposal_hash: string;
  payload: SuggestionPayload;
  evidence: SuggestionEvidence[];
  /** Threads that back the proposal; one vote per thread. */
  support_count: number;
  window_start: string;
  window_end: string;
  created_at: string;
  refreshed_at: string;
  decided_by_id: number | null;
  decided_at: string | null;
  decision_note: string | null;
  /** What was accepted, with the admin's own wording of a distinction rule. */
  accepted_payload: SuggestionPayload | null;
  /** The candidate configuration the acceptance created. */
  effective_config_id: number | null;
  /** The list entry the acceptance added; revoking removes only that one. */
  filter_entry_id: number | null;
  revoked_by_id: number | null;
  revoked_at: string | null;
  revocation_note: string | null;
}

export interface SuggestionDetail extends SuggestionItem {
  /** Redacted examples behind the proposal, at most five. */
  examples: ExampleItem[];
}

export interface SuggestionParams {
  status?: SuggestionStatus;
  kind?: SuggestionKind;
  page?: number;
  pageSize?: number;
}

export const MAX_NOTE = 1000;

export const suggestionKeys = {
  all: ['suggestions'] as const,
  list: (params: SuggestionParams) => ['suggestions', 'list', params] as const,
  detail: (id: number) => ['suggestions', 'detail', id] as const,
};

export function useSuggestions(params: SuggestionParams) {
  return useQuery({
    queryKey: suggestionKeys.list(params),
    queryFn: ({ signal }) =>
      api.get<Page<SuggestionItem>>('/api/suggestions', {
        query: {
          status: params.status,
          kind: params.kind,
          page: params.page,
          page_size: params.pageSize,
        },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}

export function useSuggestion(id: number | null) {
  return useQuery({
    enabled: id !== null,
    queryKey: suggestionKeys.detail(id ?? 0),
    queryFn: ({ signal }) => api.get<SuggestionDetail>(`/api/suggestions/${id}`, { signal }),
  });
}

/** Mines recent confirmed examples now instead of waiting for the daily job. */
export function useMineSuggestions() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      api.post<{ created: number; refreshed: number; stale: number }>('/api/suggestions/mine'),
    onSuccess: () => client.invalidateQueries({ queryKey: suggestionKeys.all }),
  });
}

function useRefreshDecisions() {
  const client = useQueryClient();
  return () =>
    Promise.all(
      [suggestionKeys.all, configKeys.all].map((queryKey) =>
        client.invalidateQueries({ queryKey }),
      ),
    );
}

/** Accepting changes only the candidate configuration; `rule` rewords a distinction. */
export function useAcceptSuggestion() {
  const refresh = useRefreshDecisions();
  return useMutation({
    mutationFn: ({ id, rule, note }: { id: number; rule?: string; note?: string }) =>
      api.post<SuggestionItem>(`/api/suggestions/${id}/accept`, { rule, note }),
    onSuccess: refresh,
  });
}

export function useRejectSuggestion() {
  const refresh = useRefreshDecisions();
  return useMutation({
    mutationFn: ({ id, note }: { id: number; note?: string }) =>
      api.post<SuggestionItem>(`/api/suggestions/${id}/reject`, { note }),
    onSuccess: refresh,
  });
}

/** Takes an accepted rule out of the next candidate; the active configuration keeps it. */
export function useRevokeSuggestion() {
  const refresh = useRefreshDecisions();
  return useMutation({
    mutationFn: ({ id, note }: { id: number; note?: string }) =>
      api.post<SuggestionItem>(`/api/suggestions/${id}/revoke`, { note }),
    onSuccess: refresh,
  });
}
