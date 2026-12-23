import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { BatchJob } from './batchJobs';
import { batchJobKeys } from './batchJobs';
import type { Page } from './client';
import { api } from './client';

export type ProposalStatus = 'pending' | 'applied' | 'discarded';

export interface ReprocessEstimate {
  conversations: number;
  tokens: number;
  uses_token_budget: boolean;
  allowed: boolean;
  reason: string | null;
  batch_size: number;
}

export interface FieldChange {
  field: string;
  before: unknown;
  after: unknown;
  /** An annotated field keeps its value when the proposal is applied. */
  locked: boolean;
}

/** A thread's new result from a forced reprocess, waiting for an admin. */
export interface Proposal {
  id: number;
  thread_id: number;
  thread_subject: string | null;
  status: ProposalStatus;
  effective_config_id: number | null;
  diff: FieldChange[];
  created_at: string;
}

/** Local days, both included. */
export interface DateRange {
  date_from: string;
  date_to: string;
}

export const reprocessKeys = {
  all: ['reprocess'] as const,
  estimate: (range: DateRange) => ['reprocess', 'estimate', range] as const,
  proposals: (status: ProposalStatus, page: number, pageSize: number) =>
    ['reprocess', 'proposals', status, page, pageSize] as const,
};

export function useReprocessEstimate(range: DateRange | null) {
  return useQuery({
    enabled: range !== null,
    queryKey: reprocessKeys.estimate(range ?? { date_from: '', date_to: '' }),
    queryFn: ({ signal }) =>
      api.get<ReprocessEstimate>('/api/reprocess/estimate', {
        query: { ...range },
        signal,
      }),
  });
}

export function useProposals(status: ProposalStatus, page: number, pageSize: number) {
  return useQuery({
    queryKey: reprocessKeys.proposals(status, page, pageSize),
    queryFn: ({ signal }) =>
      api.get<Page<Proposal>>('/api/reprocess/proposals', {
        query: { status, page, page_size: pageSize },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}

export function useStartReprocess() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (range: DateRange) => api.post<BatchJob>('/api/reprocess', range),
    onSuccess: () => client.invalidateQueries({ queryKey: batchJobKeys.all }),
  });
}

/** Applying replaces the unlocked fields; a new digest revision is still sent by hand. */
export function useDecideProposal() {
  const client = useQueryClient();
  return useMutation({
    meta: { silent: true },
    mutationFn: ({ id, action }: { id: number; action: 'apply' | 'discard' }) =>
      api.post<Proposal>(`/api/reprocess/proposals/${id}/${action}`),
    onSettled: () => client.invalidateQueries({ queryKey: reprocessKeys.all }),
  });
}
