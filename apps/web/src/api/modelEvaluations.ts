import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { BusinessLine } from './annotations';
import { api, type Page } from './client';
import { configKeys } from './configs';
import { useDatasetScope } from './datasets';
import type { Exclusion, ExportBatch } from './trainingExports';

export interface Bundle {
  id: number;
  business_line: BusinessLine;
  sha256: string;
  size_bytes: number;
  trained_at: string;
  training_export_id: number;
  data_version: string;
  training_verified: boolean;
}

interface Population {
  dataset_version: string;
  total: number;
  eligible: number;
  exclusions: Partial<Record<Exclusion, number>>;
  batch_size: number;
  concurrency: number;
}

export interface Estimate extends Population {
  classifier_configured: boolean;
}

export interface Evaluation extends Population {
  id: number;
  bundle: Bundle;
  status: 'running' | 'failed' | 'interrupted' | 'cancelled' | 'completed';
  reason: string | null;
  created_at: string;
  finished_at: string | null;
  completed: number;
  current_batch: number;
  total_batches: number;
  percentage: number;
  attempt: number;
}

export interface Scores {
  support: number;
  predicted: number;
  correct: number;
  precision: number;
  recall: number;
  f1: number;
}

export type Matrix = Record<string, Record<string, number>>;

export interface Snapshot {
  confusion?: Matrix;
  full_confusion?: Matrix;
  business_coverage: number;
  automatic: number;
  correct: number;
  automatic_per_class: Record<string, Scores>;
  full_per_class: Record<string, Scores>;
  per_class: Record<string, Scores>;
}

export interface PlatformReport {
  count: number;
  business: number;
  updates: number;
  first: Snapshot;
  latest: Snapshot;
}

export interface LicenseReport {
  confusion?: Matrix;
  count: number;
  license: number;
  macro_f1: number;
  correct_dispatch: number;
  missed: number;
  wrong_class: number;
  false_dispatch: number;
  per_class: Record<string, Scores>;
}

export interface EvaluationDetail extends Evaluation {
  scoring_version?: string;
  report: PlatformReport | LicenseReport | null;
  batches: { number: number; total: number; completed: number; failed: number }[];
}

interface Registration {
  file: File;
  training_export_id: number;
  trained_at: string;
}

interface Run {
  action: 'start';
  source_id?: number;
  bundle_id: number;
  dataset_version: string;
  batch_size: number;
  concurrency: number;
}

const jobs = '/api/model-evaluations';
const bundles = '/api/model-bundles';

function useOptions<T>(path: string, business_line: BusinessLine) {
  const { prefix } = useDatasetScope();
  return useInfiniteQuery({
    queryKey: [...prefix, 'modelOptions', path, business_line],
    gcTime: 0,
    initialPageParam: 1,
    queryFn: ({ pageParam, signal }) =>
      api.get<Page<T>>(path, { signal, query: { business_line, page: pageParam, page_size: 30 } }),
    getNextPageParam: ({ total, page, page_size }) =>
      page * page_size < total ? page + 1 : undefined,
    select: (data) => data.pages.flatMap((page) => page.items),
  });
}

export function useBundles(line: BusinessLine) {
  return useOptions<Bundle>(bundles, line);
}

export function useTrainingBatches(line: BusinessLine) {
  return useOptions<ExportBatch>('/api/datasets/training-exports', line);
}

export function useRegisterBundle(business_line: BusinessLine) {
  const { prefix } = useDatasetScope();
  const client = useQueryClient();
  return useMutation({
    meta: { silent: true },
    retry: false,
    gcTime: 0,
    mutationFn: ({ file, ...fields }: Registration) =>
      api.post<Bundle>(bundles, file, { query: { business_line, ...fields } }),
    onSuccess: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: [...prefix, 'modelOptions', bundles, business_line] }),
        client.invalidateQueries({ queryKey: configKeys.deployment }),
      ]),
  });
}

export function useModelEstimate(business_line: BusinessLine, source_id?: number, enabled = true) {
  const { prefix, refresh } = useDatasetScope();
  return useQuery({
    ...refresh,
    enabled,
    queryKey: [...prefix, 'modelEstimate', business_line, source_id],
    queryFn: ({ signal }) =>
      api.get<Estimate>(jobs + '/estimate', { signal, query: { business_line, source_id } }),
  });
}

export function useModelHistory(business_line: BusinessLine, page = 1) {
  const { prefix, refresh } = useDatasetScope();
  return useQuery({
    ...refresh,
    queryKey: [...prefix, 'modelHistory', business_line, page],
    queryFn: ({ signal }) =>
      api.get<Page<Evaluation>>(jobs, { signal, query: { business_line, page, page_size: 8 } }),
  });
}

export function useModelDetail(id: number | undefined) {
  const { prefix } = useDatasetScope();
  return useQuery({
    enabled: id !== undefined,
    queryKey: [...prefix, 'modelDetail', id],
    gcTime: 0,
    queryFn: ({ signal }) => api.get<EvaluationDetail>(jobs + '/' + id, { signal }),
    refetchInterval: (query) => (query.state.data?.status === 'running' ? 1500 : false),
  });
}

export function useModelAction(business_line: BusinessLine) {
  const { prefix } = useDatasetScope();
  const client = useQueryClient();
  return useMutation({
    meta: { silent: true },
    retry: false,
    mutationFn: (request: Run | { action: 'cancel' | 'resume'; id: number }) => {
      if (request.action !== 'start')
        return api.post<Evaluation>(jobs + '/' + request.id + '/' + request.action);
      const { bundle_id, dataset_version, batch_size, concurrency, source_id } = request;
      return api.post<Evaluation>(jobs, {
        business_line,
        source_id,
        bundle_id,
        dataset_version,
        batch_size,
        concurrency,
      });
    },
    onSettled: (result, _error, request) => {
      const id = request.action === 'start' ? result?.id : request.id;
      if (id) void client.invalidateQueries({ queryKey: [...prefix, 'modelDetail', id] });
      void client.invalidateQueries({ queryKey: [...prefix, 'modelHistory', business_line] });
      void client.invalidateQueries({ queryKey: [...prefix, 'modelEstimate', business_line] });
    },
  });
}
