import { describe, expect, it } from 'vitest';

import { loginPath, nextPath } from './redirect';

const at = (pathname: string, search = '', hash = '') => ({ pathname, search, hash });
const next = (value?: string) =>
  nextPath(new URLSearchParams(value === undefined ? {} : { next: value }));

describe('loginPath', () => {
  it('remembers the page with its query and hash', () => {
    const path = loginPath(at('/threads', '?category=demo', '#top'));

    expect(path).toBe('/login?next=%2Fthreads%3Fcategory%3Ddemo%23top');
    expect(next(new URL(path, 'http://x').searchParams.get('next')!)).toBe(
      '/threads?category=demo#top',
    );
  });

  it('leaves out the root and the sign-in page itself', () => {
    expect(loginPath(at('/'))).toBe('/login');
    expect(loginPath(at('/login', '?next=%2Fjobs'))).toBe('/login');
  });
});

describe('nextPath', () => {
  it('follows a path on this site', () => {
    expect(next('/jobs?status=failed')).toBe('/jobs?status=failed');
  });

  it.each([
    ['missing', undefined],
    ['empty', ''],
    ['another site', 'https://evil.example'],
    ['a protocol-relative address', '//evil.example/overview'],
    ['a backslash address', '/\\evil.example'],
    ['a relative path', 'overview'],
    ['the sign-in page', '/login'],
    ['the sign-in page with a query', '/login?next=%2Fjobs'],
  ])('goes to the overview for %s', (_case, value) => {
    expect(next(value)).toBe('/overview');
  });
});
