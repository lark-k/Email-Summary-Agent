import type { CustomerFilter } from '@/api/overview';
import { UNASSIGNED } from '@/api/overview';
import { parseDay } from '@/pages/overview/chart';

export const PAGE_SIZES = [10, 20, 50, 100] as const;
export const DEFAULT_PAGE_SIZE = 20;

/** A whole number above zero, or undefined. */
export function positive(value: string | null): number | undefined {
  const n = Number(value);
  return Number.isInteger(n) && n > 0 ? n : undefined;
}

/** A customer id, or `unassigned` for the threads without one. */
export function customerOf(value: string | null): CustomerFilter | undefined {
  return value === UNASSIGNED ? UNASSIGNED : positive(value);
}

/** The known values among `values`, each once, in their order. */
export function oneOf<T extends string>(values: string[], allowed: readonly T[]): T[] {
  return [...new Set(values)].filter((v): v is T => allowed.includes(v as T));
}

export function pageSizeOf(value: string | null): number {
  const size = positive(value);
  return PAGE_SIZES.includes(size as (typeof PAGE_SIZES)[number])
    ? (size as number)
    : DEFAULT_PAGE_SIZE;
}

/** A date range of the address; swapped ends are put in order. */
export function dayRangeOf(
  from: string | null,
  to: string | null,
): { dateFrom: string | undefined; dateTo: string | undefined } {
  let dateFrom = parseDay(from);
  let dateTo = parseDay(to);
  if (dateFrom && dateTo && dateFrom > dateTo) [dateFrom, dateTo] = [dateTo, dateFrom];
  return { dateFrom, dateTo };
}

/** Writes the page and its size, leaving out the defaults. */
export function writePaging(search: URLSearchParams, page: number, pageSize: number): void {
  if (page > 1) search.set('page', String(page));
  if (pageSize !== DEFAULT_PAGE_SIZE) search.set('size', String(pageSize));
}
