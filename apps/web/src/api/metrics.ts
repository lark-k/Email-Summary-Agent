import { useQuery } from '@tanstack/react-query';

import { api } from './client';

/** Corrections, review and low confidence among the week's visible threads. */
export interface OperationMetrics {
  week_start: string;
  /** Exclusive: the next Monday. */
  week_end: string;
  visible: number;
  corrected: number;
  in_review: number;
  low_confidence: number;
  correction_rate: number | null;
  review_rate: number | null;
  low_confidence_share: number | null;
}

export interface EvaluationPoint {
  id: number;
  created_at: string;
  effective_config_id: number | null;
  macro_f1: number | null;
  ad_false_kill_rate: number | null;
  case_count: number;
  /** Whether the run evaluated the configuration that is active now. */
  active: boolean;
}

export interface MetricsTrend {
  /** Oldest first, up to the current week. */
  weeks: OperationMetrics[];
  evaluations: EvaluationPoint[];
}

export const TREND_WEEKS = [4, 8, 12, 26] as const;
export type TrendWeeks = (typeof TREND_WEEKS)[number];

export function useMetricsTrend(weeks: TrendWeeks) {
  return useQuery({
    queryKey: ['metrics', 'trend', weeks] as const,
    queryFn: ({ signal }) =>
      api.get<MetricsTrend>('/api/metrics/trend', { query: { weeks }, signal }),
  });
}
