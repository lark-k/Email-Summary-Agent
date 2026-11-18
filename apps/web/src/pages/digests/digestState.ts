import dayjs from 'dayjs';

import type { CustomerFilter, Priority } from '@/api/overview';
import { PRIORITIES } from '@/api/overview';
import { CATEGORY_CODE } from '@/api/settings';
import { customerOf, oneOf, positive } from '@/app/urlParams';
import { parseDay } from '@/pages/overview/chart';

const DAY_FORMAT = 'YYYY-MM-DD';

/** What a digest view is scoped to, as a recipient rule would scope it. */
export interface DigestFilters {
  groupId: number | undefined;
  category: string | undefined;
  customer: CustomerFilter | undefined;
  /** Narrows the listed threads only; the counts stay those of the scope. */
  priorities: Priority[];
}

export const NO_DIGEST_FILTERS: DigestFilters = {
  groupId: undefined,
  category: undefined,
  customer: undefined,
  priorities: [],
};

export function readDigestFilters(search: URLSearchParams): DigestFilters {
  const category = search.get('category');
  return {
    groupId: positive(search.get('group')),
    category: category && CATEGORY_CODE.test(category) ? category : undefined,
    customer: customerOf(search.get('customer')),
    priorities: oneOf(search.getAll('priority'), PRIORITIES),
  };
}

export function writeDigestFilters(search: URLSearchParams, filters: DigestFilters): void {
  if (filters.groupId) search.set('group', String(filters.groupId));
  if (filters.category) search.set('category', filters.category);
  if (filters.customer) search.set('customer', String(filters.customer));
  for (const p of filters.priorities) search.append('priority', p);
}

export function activeDigestFilters(filters: DigestFilters): number {
  return [
    filters.groupId,
    filters.category,
    filters.customer,
    filters.priorities.length > 0,
  ].filter(Boolean).length;
}

/** The Monday of the week that `day` falls in. */
export function mondayOf(day: string): string {
  const date = dayjs(day);
  return date.subtract((date.day() + 6) % 7, 'day').format(DAY_FORMAT);
}

/** The week of the address as its Monday; any day of a week stands for that week. */
export function readWeek(search: URLSearchParams): string | undefined {
  const day = parseDay(search.get('week'));
  return day && mondayOf(day);
}
