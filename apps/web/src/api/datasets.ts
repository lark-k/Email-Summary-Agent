import { useQuery } from '@tanstack/react-query';

import { annotationKeys, type BusinessLine, type Purpose } from './annotations';
import { api, type Page } from './client';
import { useMe } from './session';
import type { SenderKind } from './threads';

export type Dataset = Purpose | 'pending' | 'isolated';
export type Review = 'labeled' | 'reviewed';
export type Availability =
  'available' | 'missing' | 'expired' | 'disabled' | 'not_frozen' | 'restricted';

export interface Counts {
  train: number;
  train_with_text: number;
  eval: number;
  eval_with_text: number;
  pending: number;
  isolated: number;
}

export interface CategoryStats extends Counts {
  category: string;
  name: string | null;
  name_zh: string | null;
  train_units: number;
  train_minimum: number | null;
  train_gap: number | null;
  eval_gap: number;
}

export interface Coverage {
  business_line: BusinessLine;
  eval_minimum: number;
  categories: CategoryStats[];
}

export const ASSESSMENTS = [
  'correct',
  'incorrect',
  'correct_dispatch',
  'missed',
  'wrong_class',
  'false_dispatch',
] as const;

export interface Filters {
  business_line: BusinessLine;
  dataset: Dataset;
  category?: string;
  review_status?: Review;
  usable?: boolean;
  q?: string;
  page?: number;
  run_id?: number;
  result?: (typeof ASSESSMENTS)[number];
  expected?: string;
  predicted?: string;
}

export interface DatasetThread {
  thread_id: number;
  subject: string | null;
  last_at: string | null;
  category: string;
  platform_name: string | null;
  platform_name_zh: string | null;
  review_status: Review;
  dataset: Dataset;
  availability: Availability;
}

export interface DatasetDetail extends DatasetThread {
  source: 'import' | 'label' | 'correction';
  sources: { file: string; row: number }[];
  author: string | null;
  reason: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  confirmed_at: string | null;
  group_id: number | null;
  fold: number | null;
  membership: Dataset | 'holdout' | 'negative';
  messages: {
    id: number;
    sender_kind: SenderKind | null;
    internal_date: string;
    cleaned_body: string | null;
    expired: boolean;
  }[];
}

const root = '/api/datasets';

// A reassignment can revoke access while the list or detail is open.
export function useDatasetScope() {
  const me = useMe().data;
  return {
    prefix: [...annotationKeys.datasets, me?.id, me?.role],
    refresh: { staleTime: 0, gcTime: 0, refetchInterval: 15_000, refetchOnWindowFocus: true },
  };
}

export function useDatasetSummary(business_line: BusinessLine) {
  const { prefix, refresh } = useDatasetScope();
  return useQuery({
    ...refresh,
    queryKey: [...prefix, 'summary', business_line],
    queryFn: ({ signal }) =>
      api.get<Coverage>(`${root}/summary`, { query: { business_line }, signal }),
  });
}

export function useDatasetThreads(filters: Filters) {
  const { prefix, refresh } = useDatasetScope();
  return useQuery({
    ...refresh,
    queryKey: [...prefix, 'threads', filters],
    queryFn: ({ signal }) =>
      api.get<Page<DatasetThread>>(`${root}/threads`, {
        query: { ...filters, page_size: 20 },
        signal,
      }),
  });
}

export function useDatasetDetail(business_line: BusinessLine, threadId: number | undefined) {
  const { prefix, refresh } = useDatasetScope();
  return useQuery({
    ...refresh,
    enabled: threadId !== undefined,
    queryKey: [...prefix, 'detail', business_line, threadId],
    queryFn: ({ signal }) =>
      api.get<DatasetDetail>(`${root}/threads/${threadId}`, { query: { business_line }, signal }),
  });
}
