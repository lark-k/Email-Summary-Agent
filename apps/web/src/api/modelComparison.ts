import { useMutation, useQuery } from '@tanstack/react-query';

import type { BusinessLine } from './annotations';
import { api, type Page } from './client';
import { configKeys, type ConfigRef, useRefreshConfigs } from './configs';
import { type Filters, useDatasetScope } from './datasets';
import type { Bundle, LicenseReport, Matrix, Scores, Snapshot } from './modelEvaluations';
import type { Workflows } from './settings';

export type Stage = 'first' | 'latest';
export type Mode = 'raw' | 'full' | 'automatic';

interface Reference {
  model_sha256: string;
  folds: number;
  report_sha256: string;
  method: 'stratified' | 'grouped_customer_first';
}
export interface PlatformBaseline extends Reference {
  metrics: {
    count: number;
    business: number;
    updates: number;
    ever_queued: number;
    first: Omit<Snapshot, 'per_class'>;
    latest: Omit<Snapshot, 'per_class'>;
  };
  confusion: Record<Stage, Matrix>;
  excluded_without_confirmed_customer_first: number;
}
export interface LicenseBaseline extends Reference {
  metrics: LicenseReport;
  confusion: Matrix;
  grouped_comparison: LicenseReport;
}

export interface DeploymentVersion extends ConfigRef {
  workflows: Workflows;
}

export interface Deployment {
  active: DeploymentVersion;
  candidate: DeploymentVersion | null;
  candidate_line: BusinessLine | null;
  previous: DeploymentVersion | null;
  previous_line: BusinessLine | null;
  bundles: Bundle[];
  baselines: { platform?: PlatformBaseline; license?: LicenseBaseline };
}

export type ClassScores = Record<string, number | null>;
export interface ModelVersion {
  id: number;
  bundle: Bundle;
  dataset_version: string;
  scoring_version: string;
  eligible: number;
  created_at: string;
  scores:
    | { macro_f1: number; classes: ClassScores }
    | Record<Stage, { business_coverage: number; full: ClassScores; automatic: ClassScores }>;
}

export interface JointReport {
  platform_id: number;
  license_id: number;
  config_id: number;
  manifest: string;
  exclusions: Partial<Record<'unavailable' | 'no_evidence' | 'unpaired', number>>;
  report: {
    count: number;
    correct: number;
    changed: number;
    improved: number;
    regressed: number;
    confusion: Matrix;
    per_class: Record<string, Scores>;
  } | null;
}

export interface CaseFilter extends Pick<Filters, 'result' | 'expected' | 'predicted' | 'page'> {
  stage?: Stage;
  mode?: Mode;
  license_id?: number;
  config_id?: number;
  manifest?: string;
}
export interface ScoredThread {
  thread_id: number;
  position: number;
  subject: string | null;
  readable: boolean;
  expected: string;
  predicted: string;
  raw: string;
  scores: Record<string, number> | null;
  correct: boolean;
  automatic: boolean | null;
  before: string | null;
  license_code: string | null;
  license_scores: Record<string, number> | null;
}

const deployments = '/api/model-deployments';
const jobs = '/api/model-evaluations';

export function useDeployment() {
  const { prefix, refresh } = useDatasetScope();
  return useQuery({
    ...refresh,
    queryKey: [...configKeys.deployment, ...prefix],
    queryFn: ({ signal }) => api.get<Deployment>(deployments, { signal }),
  });
}

export function useProposeModel() {
  const refresh = useRefreshConfigs();
  return useMutation({
    retry: false,
    mutationFn: (body: { business_line: BusinessLine; active_id: number; evaluation_id: number }) =>
      api.post<DeploymentVersion>(deployments + '/candidate', body),
    onSettled: refresh,
  });
}

export function useVersions(business_line: BusinessLine, enabled = true) {
  const { prefix, refresh } = useDatasetScope();
  return useQuery({
    ...refresh,
    enabled,
    queryKey: [...prefix, 'versions', business_line],
    queryFn: ({ signal }) =>
      api.get<ModelVersion[]>(jobs + '/versions', { signal, query: { business_line } }),
  });
}

export function useCoordination(
  platform: number | undefined,
  license_id: number | undefined,
  config_id: number,
) {
  const { prefix } = useDatasetScope();
  return useQuery({
    enabled: !!(platform && license_id && config_id),
    gcTime: 0,
    queryKey: [...prefix, 'joint', platform, license_id, config_id],
    queryFn: ({ signal }) =>
      api.get<JointReport>(jobs + '/' + platform + '/coordination', {
        signal,
        query: { license_id, config_id },
      }),
  });
}

export function useScoredThreads(id: number, filters: CaseFilter, enabled: boolean) {
  const { prefix } = useDatasetScope();
  return useQuery({
    enabled,
    gcTime: 0,
    queryKey: [...prefix, 'scoredThreads', id, filters],
    queryFn: ({ signal }) =>
      api.get<Page<ScoredThread>>(jobs + '/' + id + '/cases', {
        signal,
        query: { ...filters, page_size: 20 },
      }),
  });
}
