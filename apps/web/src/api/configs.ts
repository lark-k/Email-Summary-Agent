import { useQuery } from '@tanstack/react-query';

import { api } from './client';
import type { ExampleItem } from './examples';

/** A snapshot of everything that shapes processing results. */
export interface ConfigItem {
  id: number;
  pipeline_version_id: number;
  example_set_version_id: number | null;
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

export interface ExampleChange {
  example_id: number;
  /** Null once the example's source was withdrawn; its text is no longer shown. */
  example: ExampleItem | null;
}

export interface ConfigDiff {
  base: ConfigRef;
  target: ConfigRef;
  changes: SnapshotChange[];
  examples_added: ExampleChange[];
  examples_removed: ExampleChange[];
  examples_kept: number;
}

export const configKeys = {
  all: ['configs'] as const,
  status: ['configs', 'status'] as const,
  diff: ['configs', 'diff'] as const,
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
