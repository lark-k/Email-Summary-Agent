import { useQuery } from '@tanstack/react-query';

import { api } from './client';

export interface GroupItem {
  id: number;
  address: string;
  /** `List-Id` without angle brackets. */
  list_id: string | null;
  name: string;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export const settingsKeys = {
  groups: ['settings', 'groups'] as const,
};

/** Every registered group, disabled ones too, by address. */
export function useGroups() {
  return useQuery({
    queryKey: settingsKeys.groups,
    queryFn: ({ signal }) => api.get<GroupItem[]>('/api/settings/groups', { signal }),
    staleTime: 5 * 60_000,
  });
}
