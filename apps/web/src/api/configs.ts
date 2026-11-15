import { useQuery } from '@tanstack/react-query';

import { api } from './client';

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

export const configKeys = {
  status: ['configs', 'status'] as const,
};

export function useConfigStatus() {
  return useQuery({
    queryKey: configKeys.status,
    queryFn: ({ signal }) => api.get<ConfigStatus>('/api/configs', { signal }),
  });
}
