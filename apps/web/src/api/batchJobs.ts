import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { Page } from './client';
import { api } from './client';

export type BatchKind = 'reprocess' | 'eval';
export type BatchStatus =
  'running' | 'succeeded' | 'failed' | 'cancelled' | 'budget_exhausted' | 'rejected';

/** An evaluation or reprocess run started from the console; it runs after the reply. */
export interface BatchJob {
  id: number;
  kind: BatchKind;
  status: BatchStatus;
  estimated_count: number;
  estimated_tokens: number;
  processed_count: number;
  /** `batch_size` or `budget` for a refused run; how a finished one ended otherwise. */
  reason: string | null;
  cancel_requested: boolean;
  started_at: string;
  finished_at: string | null;
  effective_config_id: number | null;
  example_set_version_id: number | null;
  /** The saved evaluation run, once an evaluation finishes. */
  eval_run_id: number | null;
  created_by_id: number | null;
  params: Record<string, unknown>;
}

export const batchJobKeys = {
  all: ['batch-jobs'] as const,
  list: (kind: BatchKind) => ['batch-jobs', 'list', kind] as const,
};

const RUNNING_REFRESH_MS = 2_000;
// Enough for one run of each configuration in a comparison.
const RECENT_RUNS = 2;

/** The latest runs of a kind; while one runs, the list refreshes on its own. */
export function useBatchJobs(kind: BatchKind, pageSize = RECENT_RUNS) {
  return useQuery({
    queryKey: batchJobKeys.list(kind),
    queryFn: ({ signal }) =>
      api.get<Page<BatchJob>>('/api/batch-jobs', {
        query: { kind, page_size: pageSize },
        signal,
      }),
    placeholderData: keepPreviousData,
    refetchInterval: (query) =>
      query.state.data?.items.some((job) => job.status === 'running') ? RUNNING_REFRESH_MS : false,
  });
}

/** Calls already sent finish; the run stops before its next wave. */
export function useCancelBatchJob() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api.post<BatchJob>(`/api/batch-jobs/${id}/cancel`),
    onSuccess: () => client.invalidateQueries({ queryKey: batchJobKeys.all }),
  });
}
