import type { Priority } from '@/api/overview';
import { PRIORITIES } from '@/api/overview';
import type { SortOrder, ThreadSort, ThreadStatus } from '@/api/threads';
import { THREAD_STATUSES } from '@/api/threads';
import { parseDay } from '@/pages/overview/chart';

export const PAGE_SIZES = [10, 20, 50, 100] as const;
export const DEFAULT_PAGE_SIZE = 20;
export const DEFAULT_SORT: ThreadSort = 'last_customer_message_at';
export const DEFAULT_ORDER: SortOrder = 'desc';

const SORTS: readonly ThreadSort[] = ['last_customer_message_at', 'priority', 'confidence'];
const CATEGORY_CODE = /^[a-z][a-z_]*$/;

/** What the list shows; every field has a value, defaults included. */
export interface ListState {
  groupId: number | undefined;
  categories: string[];
  priorities: Priority[];
  statuses: ThreadStatus[];
  needsReview: boolean;
  dateFrom: string | undefined;
  dateTo: string | undefined;
  sort: ThreadSort;
  order: SortOrder;
  page: number;
  pageSize: number;
}

export type Filters = Pick<
  ListState,
  'groupId' | 'categories' | 'priorities' | 'statuses' | 'needsReview' | 'dateFrom' | 'dateTo'
>;

function positive(value: string | null): number | undefined {
  const n = Number(value);
  return Number.isInteger(n) && n > 0 ? n : undefined;
}

function oneOf<T extends string>(values: string[], allowed: readonly T[]): T[] {
  return [...new Set(values)].filter((v): v is T => allowed.includes(v as T));
}

/** The list state of an address; anything malformed falls back to its default. */
export function readListState(search: URLSearchParams): ListState {
  const sort = search.get('sort');
  const size = positive(search.get('size'));
  let dateFrom = parseDay(search.get('from'));
  let dateTo = parseDay(search.get('to'));
  if (dateFrom && dateTo && dateFrom > dateTo) [dateFrom, dateTo] = [dateTo, dateFrom];
  return {
    groupId: positive(search.get('group')),
    categories: [...new Set(search.getAll('category'))].filter((c) => CATEGORY_CODE.test(c)),
    priorities: oneOf(search.getAll('priority'), PRIORITIES),
    statuses: oneOf(search.getAll('status'), THREAD_STATUSES),
    needsReview: search.get('review') === '1',
    dateFrom,
    dateTo,
    sort: SORTS.includes(sort as ThreadSort) ? (sort as ThreadSort) : DEFAULT_SORT,
    order: search.get('order') === 'asc' ? 'asc' : DEFAULT_ORDER,
    page: positive(search.get('page')) ?? 1,
    pageSize: PAGE_SIZES.includes(size as (typeof PAGE_SIZES)[number])
      ? (size as number)
      : DEFAULT_PAGE_SIZE,
  };
}

/** The address of a list state; defaults are left out, so the plain list stays `/threads`. */
export function writeListState(state: ListState): URLSearchParams {
  const search = new URLSearchParams();
  if (state.groupId) search.set('group', String(state.groupId));
  for (const category of state.categories) search.append('category', category);
  for (const priority of state.priorities) search.append('priority', priority);
  for (const status of state.statuses) search.append('status', status);
  if (state.needsReview) search.set('review', '1');
  if (state.dateFrom) search.set('from', state.dateFrom);
  if (state.dateTo) search.set('to', state.dateTo);
  if (state.sort !== DEFAULT_SORT || state.order !== DEFAULT_ORDER) {
    search.set('sort', state.sort);
    search.set('order', state.order);
  }
  if (state.page > 1) search.set('page', String(state.page));
  if (state.pageSize !== DEFAULT_PAGE_SIZE) search.set('size', String(state.pageSize));
  return search;
}

/** How many filters narrow the list. */
export function activeFilters(state: Filters): number {
  return (
    (state.groupId ? 1 : 0) +
    state.categories.length +
    state.priorities.length +
    state.statuses.length +
    (state.needsReview ? 1 : 0) +
    (state.dateFrom || state.dateTo ? 1 : 0)
  );
}

export const NO_FILTERS: Filters = {
  groupId: undefined,
  categories: [],
  priorities: [],
  statuses: [],
  needsReview: false,
  dateFrom: undefined,
  dateTo: undefined,
};
