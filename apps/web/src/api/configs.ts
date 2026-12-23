import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from './client';
import type { GateStatus } from './evaluations';
import { evaluationKeys } from './evaluations';

/** A snapshot of everything that shapes processing results. */
export interface ConfigItem {
  id: number;
  pipeline_version_id: number;
  content_hash: string;
  snapshot: Record<string, unknown>;
  created_by_id: number | null;
  created_at: string;
}

export interface ConfigStatus {
  /** What processing uses now. */
  active: ConfigItem;
  /** Saved processing changes waiting for evaluation and activation; null when none. */
  candidate: ConfigItem | null;
}

export type ConfigRef = Omit<ConfigItem, 'pipeline_version_id' | 'snapshot'>;

export interface SnapshotChange {
  /** Keys from the snapshot root; a record with an id is named by its code, address or name. */
  path: string[];
  kind: 'added' | 'removed' | 'changed';
  before: unknown;
  after: unknown;
}

export interface ConfigDiff {
  base: ConfigRef;
  target: ConfigRef;
  changes: SnapshotChange[];
}

export type AuditAction = 'activate' | 'gate' | 'rollback' | 'discard';

export interface AuditEntry {
  id: number;
  /** `gate` is a refused activation. */
  action: AuditAction;
  actor_id: number | null;
  source: ConfigRef | null;
  target: ConfigRef | null;
  gate_status: GateStatus | null;
  reasons: string[];
  signature: string | null;
  created_at: string;
}

export interface ConfigHistory {
  /** Newest first. */
  entries: AuditEntry[];
  /** Configurations that were active before, newest first; a rollback returns to one. */
  previous: ConfigRef[];
}

export interface ActivationResult {
  status: GateStatus;
  reasons: string[];
  active: ConfigItem;
}

/** After a rollback or discard: no candidate, and the working copy back at `active`. */
export interface RestoreResult {
  active: ConfigItem;
  /** What could not be taken back: environment values, rule files, groups still in use. */
  unresolved: SnapshotChange[];
}

export const configKeys = {
  all: ['configs'] as const,
  deployment: ['configs', 'modelDeployment'] as const,
  status: ['configs', 'status'] as const,
  diff: ['configs', 'diff'] as const,
  history: ['configs', 'history'] as const,
};

export function useConfigStatus() {
  return useQuery({
    queryKey: configKeys.status,
    queryFn: ({ signal }) => api.get<ConfigStatus>('/api/configs', { signal }),
  });
}

/** What the candidate configuration changes from the active one. */
export function useConfigDiff() {
  return useQuery({
    queryKey: configKeys.diff,
    queryFn: ({ signal }) => api.get<ConfigDiff>('/api/configs/diff', { signal }),
  });
}

export function useConfigHistory() {
  return useQuery({
    queryKey: configKeys.history,
    queryFn: ({ signal }) => api.get<ConfigHistory>('/api/configs/history', { signal }),
  });
}

/**
 * Switching configurations changes the comparison and the trend. A rollback
 * or discard also restores settings and suggestion decisions.
 */
export function useRefreshConfigs() {
  const client = useQueryClient();
  return () => {
    // A switch usually removes the candidate. Its cached estimate would be refetched before
    // the comparison hides it, fail with `candidate_missing` and report a stale-data error.
    client.removeQueries({ queryKey: evaluationKeys.estimate('candidate') });
    return Promise.all(
      [configKeys.all, evaluationKeys.all, ['metrics'], ['settings'], ['suggestions']].map(
        (queryKey) => client.invalidateQueries({ queryKey }),
      ),
    );
  };
}

/** A refused gate is recorded too, so the history refreshes either way. */
export function useActivateCandidate() {
  const refresh = useRefreshConfigs();
  return useMutation({
    mutationFn: (body: { baseline_run_id: number; candidate_run_id: number; signature?: string }) =>
      api.post<ActivationResult>('/api/configs/activate', body),
    onSettled: refresh,
  });
}

export function useRollbackConfig() {
  const refresh = useRefreshConfigs();
  return useMutation({
    mutationFn: (target: number | { active_id: number; effective_config_id: number }) =>
      api.post<RestoreResult>(
        '/api/configs/rollback',
        typeof target === 'number' ? { effective_config_id: target } : target,
      ),
    onSuccess: refresh,
  });
}

/** Settings and accepted suggestions return to the active configuration too. */
export function useDiscardCandidate() {
  const refresh = useRefreshConfigs();
  return useMutation({
    mutationFn: () => api.post<RestoreResult>('/api/configs/discard'),
    onSuccess: refresh,
  });
}
