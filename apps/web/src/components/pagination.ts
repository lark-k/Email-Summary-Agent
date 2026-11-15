import type { TablePaginationConfig } from 'antd';
import type { TFunction } from 'i18next';

import { PAGE_SIZES } from '@/app/urlParams';

interface Paging {
  page: number;
  pageSize: number;
  total: number;
  t: TFunction;
  number: (value: number) => string;
}

/** The pagination of a list table: page sizes to pick from and "1–20 of 45". */
export function paginationOf({ page, pageSize, total, t, number }: Paging): TablePaginationConfig {
  return {
    current: page,
    pageSize,
    total,
    showSizeChanger: true,
    pageSizeOptions: PAGE_SIZES.map(String),
    showTotal: (count, [first, last]) =>
      t('list.range', { first: number(first), last: number(last), total: number(count) }),
  };
}
