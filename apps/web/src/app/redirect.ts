import type { Location } from 'react-router';

import { DEFAULT_PATH } from './navigation';

export const LOGIN_PATH = '/login';
const NEXT_PARAM = 'next';

/** The sign-in page, remembering `location` to come back to. */
export function loginPath(location: Pick<Location, 'pathname' | 'search' | 'hash'>): string {
  const target = `${location.pathname}${location.search}${location.hash}`;
  if (location.pathname === '/' || location.pathname === LOGIN_PATH) return LOGIN_PATH;
  return `${LOGIN_PATH}?${new URLSearchParams({ [NEXT_PARAM]: target })}`;
}

/**
 * Where to go after signing in. Only a path on this site is followed, so a crafted link
 * cannot send someone elsewhere: `//host` and `/\host` are other sites to a browser.
 */
export function nextPath(search: URLSearchParams): string {
  const next = search.get(NEXT_PARAM);
  if (!next || !next.startsWith('/') || next.startsWith('//') || next.startsWith('/\\')) {
    return DEFAULT_PATH;
  }
  if (next === LOGIN_PATH || next.startsWith(`${LOGIN_PATH}?`)) return DEFAULT_PATH;
  return next;
}
