import type { CustomerFilter, Priority } from '@/api/overview';
import type { ThreadStatus } from '@/api/threads';
import { THREAD_STATUSES } from '@/api/threads';
import { DEFAULT_PAGE_SIZE } from '@/app/urlParams';
import { DEFAULT_ORDER, DEFAULT_SORT, NO_FILTERS, writeListState } from '@/pages/threads/listState';

/** Statuses the overview counts as unreplied: every status except a reply. */
export const UNREPLIED_STATUSES: readonly ThreadStatus[] = THREAD_STATUSES.filter(
  (status) => status !== 'replied',
);

export interface ThreadListTarget {
  /** One business day. Both ends of the list's range, so the day matches the overview. */
  date: string;
  groupId?: number;
  customer?: CustomerFilter;
  categories?: readonly string[];
  priorities?: readonly Priority[];
  statuses?: readonly ThreadStatus[];
  keyCustomers?: boolean;
}

/** The thread list for one overview slice, in the list's own address format. */
export function threadListLink(target: ThreadListTarget): string {
  const search = writeListState({
    ...NO_FILTERS,
    groupId: target.groupId,
    customer: target.customer,
    categories: target.categories ? [...target.categories] : [],
    priorities: target.priorities ? [...target.priorities] : [],
    statuses: target.statuses ? [...target.statuses] : [],
    dateFrom: target.date,
    dateTo: target.date,
    keyCustomers: target.keyCustomers ?? false,
    sort: DEFAULT_SORT,
    order: DEFAULT_ORDER,
    page: 1,
    pageSize: DEFAULT_PAGE_SIZE,
  });
  const query = search.toString();
  return query ? `/threads?${query}` : '/threads';
}
