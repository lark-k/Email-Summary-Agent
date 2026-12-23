import type { Page } from '@/api/client';

export interface Cursor {
  page: number;
  anchor?: 'next' | number;
  pick?: number | 'last';
}

export function currentId(
  data: Page<{ id: number }> | undefined,
  cursor: Cursor,
  fallback?: number,
) {
  if (!data) return;
  const { items } = data;
  if (cursor.pick === 'last') return items.at(-1)?.id;
  const id = cursor.pick ?? cursor.anchor;
  return items.find((item) => item.id === id)?.id ?? fallback;
}
