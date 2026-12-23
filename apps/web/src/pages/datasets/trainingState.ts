import { buildUrl } from '@/api/client';
import type { Exclusion, Outcome, TrainingFilters, TrainingView } from '@/api/trainingExports';
import { DATASETS_PATH } from '@/app/navigation';

import { positiveId, readFilters } from './datasetState';

const outcomes: Outcome[] = ['included', 'priority', 'excluded'];
const reasons: Exclusion[] = [
  'pending',
  'eval',
  'isolated',
  'missing',
  'expired',
  'disabled',
  'not_frozen',
  'restricted',
  'unsupported',
  'group_limit',
];

export function trainingUrl(filters: TrainingFilters, thread?: number) {
  return buildUrl(DATASETS_PATH, { ...filters, thread });
}

export function readTraining(params: URLSearchParams, view: TrainingView): TrainingFilters {
  const { business_line, q, category, page } = readFilters(params);
  const base = { business_line, view, q, category, page };
  if (view === 'disagreements') {
    return {
      ...base,
      predicted: params.get('predicted') || undefined,
      model_version: params.get('model_version') || undefined,
    };
  }
  const reason = reasons.find((value) => value === params.get('reason'));
  return {
    ...base,
    batch_id: positiveId(params.get('batch_id')),
    reason,
    outcome: reason ? 'excluded' : outcomes.find((value) => value === params.get('outcome')),
  };
}

export function shortVersion(version: string) {
  return version.length > 20 ? `${version.slice(0, 10)}…${version.slice(-6)}` : version;
}
