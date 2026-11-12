import { keepPreviousData, useQuery } from '@tanstack/react-query';

import { api } from './client';

export type Priority = 'high' | 'medium' | 'low';

export const PRIORITIES: readonly Priority[] = ['high', 'medium', 'low'];

export const UNCLASSIFIED = 'unclassified';

export interface GroupInfo {
  id: number;
  address: string;
  name: string;
}

export interface CategoryCount {
  /** A category code, e.g. `quote_new`; `unclassified` for threads without a category. */
  category: string;
  /** The category name, which stays in English in both languages. */
  name: string;
  count: number;
}

export interface TrendPoint {
  /** `YYYY-MM-DD`, a local business day. */
  date: string;
  total: number;
  high: number;
  medium: number;
  low: number;
  excluded: number;
}

export interface Overview {
  date: string;
  timezone: string;
  group: GroupInfo | null;
  total: number;
  /** Every category in sort order, including zeros. */
  categories: CategoryCount[];
  /** Every priority, high first, including zeros. */
  priorities: { priority: Priority; count: number }[];
  excluded: { marketing: number; system_notifications: number };
  /** The 14 days ending on `date`, oldest first. */
  trend: TrendPoint[];
}

export interface OverviewParams {
  /** Without a date the API uses today in its time zone. */
  date?: string;
  groupId?: number;
}

export const overviewKeys = {
  day: (params: OverviewParams) => ['overview', params.date ?? 'today', params.groupId ?? 'all'],
};

/** Counts of one day; the previous day stays on screen while another loads. */
export function useOverview(params: OverviewParams) {
  return useQuery({
    queryKey: overviewKeys.day(params),
    queryFn: ({ signal }) =>
      api.get<Overview>('/api/overview', {
        query: { date: params.date, group_id: params.groupId },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}
