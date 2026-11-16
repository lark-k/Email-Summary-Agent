import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { BatchJob } from './batchJobs';
import { batchJobKeys } from './batchJobs';
import type { Page } from './client';
import { api } from './client';
import type { ConfigRef } from './configs';

export type EvalTarget = 'active' | 'candidate';
export type GateStatus = 'pass' | 'fail' | 'needs_signature' | 'not_comparable';

/** Scores of one configuration on the held-out evaluation cases. */
export interface EvalRun {
  id: number;
  effective_config_id: number | null;
  example_set_version_id: number | null;
  macro_f1: number | null;
  ad_false_kill_rate: number | null;
  parsing_pass_rate: number | null;
  recall: Record<string, number>;
  /** Expected category, then predicted category, to the number of cases. */
  confusion: Record<string, Record<string, number>>;
  case_count: number;
  created_at: string;
}

export interface EvaluationEstimate {
  target: EvalTarget;
  conversations: number;
  tokens: number;
  allowed: boolean;
  reason: string | null;
  batch_size: number;
}

export interface GateInfo {
  status: GateStatus;
  /** Codes such as `macro_f1_drop` or `recall_drop:<category>`. */
  reasons: string[];
  comparable: boolean;
  sufficient: boolean;
}

export interface Comparison {
  active: ConfigRef;
  candidate: ConfigRef | null;
  /** The example set both runs must use: the candidate's. */
  example_set_version_id: number | null;
  baseline: EvalRun | null;
  proposed: EvalRun | null;
  gate: GateInfo | null;
  case_counts: Record<string, number>;
  min_cases_per_category: number;
}

export const evaluationKeys = {
  all: ['evaluations'] as const,
  comparison: ['evaluations', 'comparison'] as const,
  estimate: (target: EvalTarget) => ['evaluations', 'estimate', target] as const,
  runs: ['evaluations', 'runs'] as const,
};

export function useComparison() {
  return useQuery({
    queryKey: evaluationKeys.comparison,
    queryFn: ({ signal }) => api.get<Comparison>('/api/evaluations/comparison', { signal }),
  });
}

export function useEvaluationEstimate(target: EvalTarget, enabled = true) {
  return useQuery({
    enabled,
    queryKey: evaluationKeys.estimate(target),
    queryFn: ({ signal }) =>
      api.get<EvaluationEstimate>('/api/evaluations/estimate', { query: { target }, signal }),
  });
}

export function useEvalRuns(pageSize = 50) {
  return useQuery({
    queryKey: evaluationKeys.runs,
    queryFn: ({ signal }) =>
      api.get<Page<EvalRun>>('/api/evaluations', { query: { page_size: pageSize }, signal }),
  });
}

export function useStartEvaluation() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (target: EvalTarget) => api.post<BatchJob>('/api/evaluations', { target }),
    onSuccess: () => client.invalidateQueries({ queryKey: batchJobKeys.all }),
  });
}
