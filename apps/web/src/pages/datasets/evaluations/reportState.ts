import type { BusinessLine } from '@/api/annotations';
import { buildUrl } from '@/api/client';
import type { CaseFilter, Mode, ModelVersion, Stage } from '@/api/modelComparison';
import type { EvaluationDetail } from '@/api/modelEvaluations';
import { DATASETS_PATH } from '@/app/navigation';

export const views = ['classes', 'confusion', 'comparison', 'joint'] as const;
export type ReportView = (typeof views)[number];
export type Drill = (filters: CaseFilter) => string;

export function reportUrl(
  business_line: BusinessLine,
  job_id: number,
  tab: ReportView,
  stage?: Stage,
  options: { partner?: number; mode?: Mode } = {},
) {
  return buildUrl(DATASETS_PATH, {
    view: 'evaluations',
    business_line,
    job_id,
    tab,
    stage,
    ...options,
  });
}

export function caseUrl(
  business_line: BusinessLine,
  job_id: number,
  filters: CaseFilter,
  tab: ReportView = 'classes',
  origin?: number,
) {
  return buildUrl(DATASETS_PATH, {
    view: 'scores',
    dataset: 'eval',
    business_line,
    job_id,
    tab,
    origin,
    ...filters,
  });
}

export function comparable(versions: ModelVersion[], run: EvaluationDetail) {
  return versions.filter(
    (v) =>
      v.bundle.business_line === run.bundle.business_line &&
      v.dataset_version === run.dataset_version &&
      v.scoring_version === run.scoring_version,
  );
}

export function sortedCodes(rows: Record<string, unknown>, order: string[]) {
  return [...new Set([...order.filter((code) => Object.hasOwn(rows, code)), ...Object.keys(rows)])];
}
