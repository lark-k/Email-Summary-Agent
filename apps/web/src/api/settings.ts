import { useQuery } from '@tanstack/react-query';

import { api } from './client';
import type { Priority } from './overview';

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

export interface CategoryPriority {
  category: string;
  /** The category name, which stays in English in both languages. */
  category_name: string;
  priority: Priority;
}

export const settingsKeys = {
  groups: ['settings', 'groups'] as const,
  priorities: ['settings', 'priorities'] as const,
};

/** Every registered group, disabled ones too, by address. */
export function useGroups() {
  return useQuery({
    queryKey: settingsKeys.groups,
    queryFn: ({ signal }) => api.get<GroupItem[]>('/api/settings/groups', { signal }),
    staleTime: 5 * 60_000,
  });
}

/** Every category in display order with its default priority. */
export function useCategoryPriorities() {
  return useQuery({
    queryKey: settingsKeys.priorities,
    queryFn: ({ signal }) => api.get<CategoryPriority[]>('/api/settings/priorities', { signal }),
    staleTime: 5 * 60_000,
  });
}
