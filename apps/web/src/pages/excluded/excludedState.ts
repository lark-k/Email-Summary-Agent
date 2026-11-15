import { EXCLUSION_KINDS } from '@/api/exclusions';
import type { ExclusionKind } from '@/api/threads';
import {
  dayRangeOf,
  DEFAULT_PAGE_SIZE,
  oneOf,
  pageSizeOf,
  positive,
  writePaging,
} from '@/app/urlParams';

export interface ExcludedFilters {
  groupId: number | undefined;
  dateFrom: string | undefined;
  dateTo: string | undefined;
}

export interface ExcludedListState extends ExcludedFilters {
  /** Ads and system notifications are listed apart; ads come first. */
  kind: ExclusionKind;
  page: number;
  pageSize: number;
}

export const NO_EXCLUDED_FILTERS: ExcludedFilters = {
  groupId: undefined,
  dateFrom: undefined,
  dateTo: undefined,
};

export function readExcludedState(search: URLSearchParams): ExcludedListState {
  return {
    kind: oneOf([search.get('kind') ?? ''], EXCLUSION_KINDS)[0] ?? 'marketing',
    groupId: positive(search.get('group')),
    ...dayRangeOf(search.get('from'), search.get('to')),
    page: positive(search.get('page')) ?? 1,
    pageSize: pageSizeOf(search.get('size')),
  };
}

export function writeExcludedState(state: ExcludedListState): URLSearchParams {
  const search = new URLSearchParams();
  if (state.kind !== 'marketing') search.set('kind', state.kind);
  if (state.groupId) search.set('group', String(state.groupId));
  if (state.dateFrom) search.set('from', state.dateFrom);
  if (state.dateTo) search.set('to', state.dateTo);
  writePaging(search, state.page, state.pageSize);
  return search;
}

/** The excluded list of `kind` for a span of days, in the group of the view linking to it. */
export function excludedLink(
  kind: ExclusionKind,
  from: string,
  to: string,
  groupId: number | undefined,
): string {
  return `/excluded?${writeExcludedState({
    kind,
    groupId,
    dateFrom: from,
    dateTo: to,
    page: 1,
    pageSize: DEFAULT_PAGE_SIZE,
  }).toString()}`;
}

export function activeExcludedFilters(f: ExcludedFilters): number {
  return [f.groupId, f.dateFrom || f.dateTo].filter(Boolean).length;
}

/** The domain of an address, or undefined when it has none. */
export function domainOf(address: string | null): string | undefined {
  const at = address?.lastIndexOf('@') ?? -1;
  return at > 0 ? address!.slice(at + 1).toLowerCase() || undefined : undefined;
}
