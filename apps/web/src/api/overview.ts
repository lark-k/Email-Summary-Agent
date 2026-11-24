import { keepPreviousData, useQuery } from '@tanstack/react-query';

import { api } from './client';

export type Priority = 'high' | 'medium' | 'low';

export const PRIORITIES: readonly Priority[] = ['high', 'medium', 'low'];

export const UNCLASSIFIED = 'unclassified';

/** The customer filter value of threads no customer is assigned to. */
export const UNASSIGNED = 'unassigned';

/** One customer by id, or the unassigned threads. Every customer's domains count as one. */
export type CustomerFilter = number | typeof UNASSIGNED;

/** The query of a customer filter; the API refuses an id together with `unassigned`. */
export function customerQuery(customer: CustomerFilter | undefined) {
  return customer === UNASSIGNED ? { unassigned: true } : { customer_id: customer };
}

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

/** Threads of one customer, or of every thread without one when `id` is null. */
export interface CustomerOverview {
  id: number | null;
  name: string | null;
  /** Threads with customer mail on the day. */
  threads: number;
  /** How many of those still wait for a reply. */
  unreplied: number;
  /** The 14 days ending on the day, oldest first. */
  trend: { date: string; total: number }[];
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
  /** Customers with mail in the trend by name, unassigned last; a filtered one even without. */
  customers: CustomerOverview[];
}

export interface OverviewParams {
  /** Without a date the API uses today in its time zone. */
  date?: string;
  groupId?: number;
  customer?: CustomerFilter;
  keyCustomers?: boolean;
}

export const overviewKeys = {
  day: (params: OverviewParams) => [
    'overview',
    params.date ?? 'today',
    params.groupId ?? 'all',
    params.customer ?? 'all',
    params.keyCustomers ? 'key' : 'all',
  ],
};

/** Counts of one day; the previous day stays on screen while another loads. */
export function useOverview(params: OverviewParams) {
  return useQuery({
    queryKey: overviewKeys.day(params),
    queryFn: ({ signal }) =>
      api.get<Overview>('/api/overview', {
        query: {
          date: params.date,
          group_id: params.groupId,
          ...customerQuery(params.customer),
          key_customers: params.keyCustomers || undefined,
        },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}
