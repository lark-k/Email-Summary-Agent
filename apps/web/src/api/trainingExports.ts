import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { BusinessLine } from './annotations';
import { api, ApiError, type Page, UNEXPECTED_RESPONSE } from './client';
import { type Availability, type Dataset, useDatasetScope } from './datasets';

export type TrainingView = 'exports' | 'disagreements';
export type Outcome = 'included' | 'excluded' | 'priority';
export type Exclusion =
  Exclude<Dataset, 'train'> | Exclude<Availability, 'available'> | 'unsupported' | 'group_limit';

export interface TrainingFilters {
  business_line: BusinessLine;
  view: TrainingView;
  q?: string;
  category?: string;
  page?: number;
  predicted?: string;
  model_version?: string;
  batch_id?: number;
  reason?: Exclusion;
  outcome?: Outcome;
}

export interface TrainingRow {
  thread_id: number;
  subject: string | null;
  dataset: Dataset;
  category: string;
  subtype: string | null;
  platform_name_zh: string | null;
  group_id: number | null;
  fold: number | null;
  prediction_id: number | null;
  predicted_category: string | null;
  model_version: string | null;
  prediction_source: 'live' | 'reprocess' | 'eval' | null;
  predicted_at: string | null;
  disagrees: boolean;
  reason: Exclusion | null;
  position: number | null;
}

export interface ExportBatch {
  id: number;
  business_line: BusinessLine;
  created_at: string;
  created_by_id: number;
  data_version: string;
  included: number;
  excluded: number;
  priority: number;
}

interface Disagreements extends Page<TrainingRow> {
  versions: string[];
  compared: number;
  mismatches: number;
}

export interface Selection extends Page<TrainingRow> {
  batch: ExportBatch | null;
  included: number;
  priority: number;
  reasons: Partial<Record<Exclusion, number>>;
}

const root = '/api/datasets/training-exports';

export function useTrainingRows(filters: TrainingFilters) {
  const { prefix, refresh } = useDatasetScope();
  const { view, ...query } = filters;
  return useQuery({
    ...refresh,
    queryKey: [...prefix, 'training', filters],
    queryFn: ({ signal }) =>
      api.get<Selection | Disagreements>(
        view === 'exports' ? `${root}/rows` : '/api/datasets/disagreements',
        { query: { ...query, page_size: 20 }, signal },
      ),
  });
}

export function useExportHistory(business_line: BusinessLine, page: number) {
  const { prefix, refresh } = useDatasetScope();
  return useQuery({
    ...refresh,
    queryKey: [...prefix, 'history', business_line, page],
    queryFn: ({ signal }) =>
      api.get<Page<ExportBatch>>(root, {
        query: { business_line, page, page_size: 8 },
        signal,
      }),
  });
}

type Download = { type: 'create' } | { type: 'file' | 'manifest'; batch: number };

export function useTrainingDownload(business_line: BusinessLine) {
  const { prefix } = useDatasetScope();
  const client = useQueryClient();
  return useMutation({
    retry: false,
    mutationFn: async (action: Download) => {
      const response =
        action.type === 'create'
          ? await api.download('POST', root, { body: { business_line } })
          : await api.download('GET', `${root}/${action.batch}/${action.type}`, {
              query: { business_line },
            });
      const id = Number(response.headers.get('X-Training-Export-Id'));
      const name = response.headers
        .get('Content-Disposition')
        ?.match(/filename="([\w.-]+\.jsonl)"/)?.[1];
      if (
        !name ||
        !Number.isSafeInteger(id) ||
        id <= 0 ||
        !response.headers.get('Content-Type')?.includes('application/x-ndjson')
      ) {
        throw new ApiError({ status: response.status, code: UNEXPECTED_RESPONSE });
      }
      // Keep mail out of the query cache. Release the in-memory download after navigation.
      const link = document.createElement('a');
      link.href = URL.createObjectURL(await response.blob());
      link.download = name;
      try {
        link.click();
      } finally {
        window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      }
      return id;
    },
    onSuccess: (_, action) => {
      if (action.type === 'create')
        void client.invalidateQueries({ queryKey: [...prefix, 'history', business_line] });
    },
  });
}
