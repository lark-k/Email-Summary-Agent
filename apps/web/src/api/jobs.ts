import { keepPreviousData, useQuery } from '@tanstack/react-query';

import type { Page } from './client';
import { api } from './client';

export type JobStatus = 'running' | 'succeeded' | 'failed';

export const JOB_STATUSES: readonly JobStatus[] = ['running', 'succeeded', 'failed'];

/** The worker's jobs, in the order they run during a day. */
export const JOB_NAMES = [
  'sync',
  'classify',
  'license_dispatch',
  'send',
  'daily_digest',
  'weekly_digest',
  'mine_suggestions',
] as const;

export type JobName = (typeof JOB_NAMES)[number];

export interface JobRun {
  id: number;
  job_name: string;
  status: JobStatus;
  /** 1 for the first try of a run, higher for retries. */
  attempt: number;
  started_at: string;
  finished_at: string | null;
  processed_count: number;
  /** Per-step counts, `duration_ms`, and `retryable` on failure. */
  details: Record<string, unknown>;
  error_code: string | null;
  error_detail: string | null;
}

export interface JobParams {
  jobNames?: readonly string[];
  statuses?: readonly JobStatus[];
  page?: number;
  pageSize?: number;
}

export const jobKeys = {
  list: (params: JobParams) => ['jobs', 'list', params] as const,
};

/** While a run on the page is still going, the page refreshes on its own. */
const RUNNING_REFRESH_MS = 10_000;

export function useJobs(params: JobParams) {
  return useQuery({
    queryKey: jobKeys.list(params),
    queryFn: ({ signal }) =>
      api.get<Page<JobRun>>('/api/jobs', {
        query: {
          job_name: params.jobNames,
          status: params.statuses,
          page: params.page,
          page_size: params.pageSize,
        },
        signal,
      }),
    placeholderData: keepPreviousData,
    refetchInterval: (query) =>
      query.state.data?.items.some((run) => run.status === 'running') ? RUNNING_REFRESH_MS : false,
  });
}
