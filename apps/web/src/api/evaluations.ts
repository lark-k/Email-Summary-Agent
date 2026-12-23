import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { BatchJob } from './batchJobs';
import { batchJobKeys } from './batchJobs';
import type { Page } from './client';
import { api } from './client';
import type { ConfigRef } from './configs';

export type EvalTarget = 'active' | 'candidate';
export type GateStatus = 'pass' | 'fail' | 'needs_signature' | 'not_comparable';

export interface LicenseReport {
  dataset_version: string;
  shared_count: number;
  supplemented: boolean;
  created_at: string;
  count: number;
  license: number;
  correct_dispatch: number;
  missed: number;
  wrong_class: number;
  false_dispatch: number;
  macro_f1: number | null;
  confusion: Record<string, Record<string, number>>;
}

/** Scores of one configuration on the held-out evaluation cases. */
export interface EvalRun {
  id: number;
  effective_config_id: number | null;
  macro_f1: number | null;
  ad_false_kill_rate: number | null;
  parsing_pass_rate: number | null;
  recall: Record<string, number>;
  /** Expected category, then predicted category, to the number of cases. */
  confusion: Record<string, Record<string, number>>;
  case_count: number;
  license_report: LicenseReport | null;
  created_at: string;
}

export interface EvaluationEstimate {
  target: EvalTarget;
  conversations: number;
  platform_cases: number;
  license_cases: number;
  tokens: number;
  uses_token_budget: boolean;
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
  baseline: EvalRun | null;
  proposed: EvalRun | null;
  license_reference: {
    config_ids: number[];
    count: number;
    folds: number;
    macro_f1: number;
  } | null;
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

/** Both release screens evaluate the entire selection in batches, for the displayed snapshot. */
function evaluationRequest(target: EvalTarget, configId: number) {
  return { target, multiple_batches: true, effective_config_id: configId };
}

export function useEvaluationEstimate(target: EvalTarget, configId: number) {
  return useQuery({
    queryKey: [...evaluationKeys.estimate(target), configId],
    queryFn: ({ signal }) =>
      api.get<EvaluationEstimate>('/api/evaluations/estimate', {
        query: evaluationRequest(target, configId),
        signal,
      }),
  });
}

export function useEvalRuns(pageSize = 50) {
  return useQuery({
    queryKey: evaluationKeys.runs,
    queryFn: ({ signal }) =>
      api.get<Page<EvalRun>>('/api/evaluations', { query: { page_size: pageSize }, signal }),
  });
}

export function useStartEvaluation(configId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (target: EvalTarget) =>
      api.post<BatchJob>('/api/evaluations', evaluationRequest(target, configId)),
    onSettled: () =>
      Promise.all(
        [batchJobKeys.all, evaluationKeys.all].map((queryKey) =>
          client.invalidateQueries({ queryKey }),
        ),
      ),
  });
}
