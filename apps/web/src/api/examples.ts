import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { Page } from './client';
import { api } from './client';
import { configKeys } from './configs';

/** A redacted reference example built from a thread confirmed as an example. */
export interface ExampleItem {
  id: number;
  confirmation_id: number;
  thread_id: number;
  category: string;
  subject: string | null;
  text: string;
  reason: Record<string, unknown> | null;
  redaction_policy: Record<string, unknown>;
  content_hash: string;
  created_by_id: number;
  created_at: string;
  /** Set while an admin keeps the example out of the next candidate. */
  disabled_at: string | null;
  disabled_by_id: number | null;
}

/** An example with the example sets it is in. */
export interface ManagedExample extends ExampleItem {
  in_active: boolean;
  in_candidate: boolean;
}

export interface ExampleParams {
  enabled?: boolean;
  category?: string;
  page?: number;
  pageSize?: number;
}

export const exampleKeys = {
  all: ['examples'] as const,
  list: (params: ExampleParams) => ['examples', 'list', params] as const,
};

export function useExamples(params: ExampleParams) {
  return useQuery({
    queryKey: exampleKeys.list(params),
    queryFn: ({ signal }) =>
      api.get<Page<ManagedExample>>('/api/examples', {
        query: {
          enabled: params.enabled,
          category: params.category,
          page: params.page,
          page_size: params.pageSize,
        },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}

/** Changes only the candidate's example set; the active one keeps it until activation. */
export function useSetExampleEnabled() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, enabled }: { id: number; enabled: boolean }) =>
      api.post<ExampleItem>(`/api/examples/${id}/${enabled ? 'enable' : 'disable'}`),
    onSuccess: () =>
      Promise.all(
        [exampleKeys.all, configKeys.all, ['evaluations']].map((queryKey) =>
          client.invalidateQueries({ queryKey }),
        ),
      ),
  });
}
