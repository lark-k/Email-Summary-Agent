import type { CustomerFilter, Priority } from '@/api/overview';
import { PRIORITIES } from '@/api/overview';
import { CATEGORY_CODE } from '@/api/settings';
import type {
  LicenseIntent,
  LicenseStatus,
  SortOrder,
  ThreadSort,
  ThreadStatus,
} from '@/api/threads';
import { LICENSE_INTENTS, LICENSE_STATUSES, THREAD_STATUSES } from '@/api/threads';
import { customerOf, dayRangeOf, oneOf, pageSizeOf, positive, writePaging } from '@/app/urlParams';

export const DEFAULT_SORT: ThreadSort = 'last_customer_message_at';
export const DEFAULT_ORDER: SortOrder = 'desc';

const SORTS: readonly ThreadSort[] = ['last_customer_message_at', 'priority', 'confidence'];

/** What the list shows; every field has a value, defaults included. */
export interface ListState {
  groupId: number | undefined;
  customer: CustomerFilter | undefined;
  categories: string[];
  priorities: Priority[];
  statuses: ThreadStatus[];
  licenseIntent: LicenseIntent | undefined;
  licenseStatus: LicenseStatus | undefined;
  needsReview: boolean;
  keyCustomers: boolean;
  dateFrom: string | undefined;
  dateTo: string | undefined;
  /** Keyword for the subject, sender and summaries. Empty when the list is not searched. */
  q: string;
  sort: ThreadSort;
  order: SortOrder;
  page: number;
  pageSize: number;
}

export type Filters = Pick<
  ListState,
  | 'groupId'
  | 'customer'
  | 'categories'
  | 'priorities'
  | 'statuses'
  | 'licenseIntent'
  | 'licenseStatus'
  | 'needsReview'
  | 'keyCustomers'
  | 'dateFrom'
  | 'dateTo'
  | 'q'
>;

/** The list state of an address; anything malformed falls back to its default. */
export function readListState(search: URLSearchParams): ListState {
  const sort = search.get('sort');
  const { dateFrom, dateTo } = dayRangeOf(search.get('from'), search.get('to'));
  return {
    groupId: positive(search.get('group')),
    customer: customerOf(search.get('customer')),
    categories: [...new Set(search.getAll('category'))].filter((c) => CATEGORY_CODE.test(c)),
    priorities: oneOf(search.getAll('priority'), PRIORITIES),
    statuses: oneOf(search.getAll('status'), THREAD_STATUSES),
    licenseIntent: oneOf(search.getAll('license_intent'), LICENSE_INTENTS)[0],
    licenseStatus: oneOf(search.getAll('license_status'), LICENSE_STATUSES)[0],
    needsReview: search.get('review') === '1',
    keyCustomers: search.get('key') === '1',
    dateFrom,
    dateTo,
    q: search.get('q') ?? '',
    sort: SORTS.includes(sort as ThreadSort) ? (sort as ThreadSort) : DEFAULT_SORT,
    order: search.get('order') === 'asc' ? 'asc' : DEFAULT_ORDER,
    page: positive(search.get('page')) ?? 1,
    pageSize: pageSizeOf(search.get('size')),
  };
}

/** The address of a list state; defaults are left out, so the plain list stays `/threads`. */
export function writeListState(state: ListState): URLSearchParams {
  const search = new URLSearchParams();
  if (state.groupId) search.set('group', String(state.groupId));
  if (state.customer) search.set('customer', String(state.customer));
  for (const category of state.categories) search.append('category', category);
  for (const priority of state.priorities) search.append('priority', priority);
  for (const status of state.statuses) search.append('status', status);
  if (state.licenseIntent) search.set('license_intent', state.licenseIntent);
  if (state.licenseStatus) search.set('license_status', state.licenseStatus);
  if (state.needsReview) search.set('review', '1');
  if (state.keyCustomers) search.set('key', '1');
  if (state.dateFrom) search.set('from', state.dateFrom);
  if (state.dateTo) search.set('to', state.dateTo);
  if (state.q.trim()) search.set('q', state.q);
  if (state.sort !== DEFAULT_SORT || state.order !== DEFAULT_ORDER) {
    search.set('sort', state.sort);
    search.set('order', state.order);
  }
  writePaging(search, state.page, state.pageSize);
  return search;
}

/** How many filters narrow the list. */
export function activeFilters(state: Filters): number {
  return (
    (state.groupId ? 1 : 0) +
    (state.customer ? 1 : 0) +
    state.categories.length +
    state.priorities.length +
    state.statuses.length +
    (state.licenseIntent ? 1 : 0) +
    (state.licenseStatus ? 1 : 0) +
    (state.needsReview ? 1 : 0) +
    (state.keyCustomers ? 1 : 0) +
    (state.dateFrom || state.dateTo ? 1 : 0) +
    (state.q.trim() ? 1 : 0)
  );
}

export const NO_FILTERS: Filters = {
  groupId: undefined,
  customer: undefined,
  categories: [],
  priorities: [],
  statuses: [],
  licenseIntent: undefined,
  licenseStatus: undefined,
  needsReview: false,
  keyCustomers: false,
  dateFrom: undefined,
  dateTo: undefined,
  q: '',
};
