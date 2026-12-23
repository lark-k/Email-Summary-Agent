import { useTranslation } from 'react-i18next';

import type { BusinessLine } from '@/api/annotations';
import { buildUrl } from '@/api/client';
import {
  ASSESSMENTS,
  type CategoryStats,
  type Counts,
  type Dataset,
  type Filters,
} from '@/api/datasets';
import type { LicenseIntent } from '@/api/threads';
import { DATASETS_PATH } from '@/app/navigation';

export const partitions = (line: BusinessLine): Dataset[] =>
  line === 'platform' ? ['train', 'eval', 'pending', 'isolated'] : ['train', 'eval', 'pending'];

export function positiveId(value: string | null) {
  const id = Number(value);
  return Number.isSafeInteger(id) && id > 0 ? id : undefined;
}

export function readFilters(params: URLSearchParams): Filters {
  const business_line = params.get('business_line') === 'license' ? 'license' : 'platform';
  const dataset = partitions(business_line).find((key) => params.get('dataset') === key) ?? 'train';
  const usable = params.get('usable');
  const status = params.get('review_status');
  const run_id = dataset === 'eval' ? positiveId(params.get('run_id')) : undefined;
  return {
    business_line,
    dataset,
    category: params.get('category') || undefined,
    review_status: status === 'labeled' || status === 'reviewed' ? status : undefined,
    usable: usable === 'true' ? true : usable === 'false' ? false : undefined,
    q: params.get('q')?.trim() || undefined,
    page: positiveId(params.get('page')),
    ...(run_id && {
      run_id,
      result: ASSESSMENTS.find((code) => code === params.get('result')),
      expected: params.get('expected') || undefined,
      predicted: params.get('predicted') || undefined,
    }),
  };
}

export function datasetUrl(filters: Filters, thread?: number) {
  return buildUrl(DATASETS_PATH, { ...filters, thread });
}

export function evaluationUrl(business_line: BusinessLine, job_id?: number) {
  return buildUrl(DATASETS_PATH, { view: 'evaluations', business_line, job_id });
}

export function totals(rows: Counts[]): Counts {
  const total = {
    train: 0,
    train_with_text: 0,
    eval: 0,
    eval_with_text: 0,
    pending: 0,
    isolated: 0,
  };
  for (const row of rows) {
    for (const key of Object.keys(total) as (keyof Counts)[]) total[key] += row[key];
  }
  return total;
}

export function useDisplay(line: BusinessLine, categories: CategoryStats[] = []) {
  const { t, i18n } = useTranslation();
  const number = new Intl.NumberFormat(i18n.language);
  const percentage = new Intl.NumberFormat(i18n.language, {
    style: 'percent',
    maximumFractionDigits: 1,
  });
  return {
    format: number.format,
    percent: percentage.format,
    category: (code: string) => {
      if (line === 'license')
        return t(`routing.intent.${code as LicenseIntent}`, { defaultValue: code });
      const item = categories.find((row) => row.category === code);
      return (i18n.language === 'zh-CN' && item?.name_zh) || item?.name || code;
    },
  };
}

export function listFilters({
  business_line,
  dataset,
  category,
  review_status,
  usable,
  q,
}: Filters): Filters {
  return { business_line, dataset, category, review_status, usable, q };
}
