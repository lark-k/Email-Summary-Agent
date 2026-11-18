import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS, overviewFixture } from '@/test/overview';
import { renderApp } from '@/test/renderApp';
import { reviewPage } from '@/test/review';
import { threadDetail } from '@/test/threads';

const ADMIN = {
  id: 1,
  email: 'ada@example.com',
  name: 'Ada Lovelace',
  role: 'admin',
  language: 'en',
};
const HEALTHY = { status: 'ok', version: '0.1.0', database: 'ok' };

function api(overrides: Parameters<typeof mockFetch>[0] = {}) {
  return mockFetch({
    '/api/me': () => jsonResponse(ADMIN),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse(HEALTHY),
    '/api/overview': () => jsonResponse(overviewFixture()),
    '/api/settings/groups': () => jsonResponse(GROUPS),
    ...overrides,
  });
}

describe('console layout', () => {
  beforeEach(() => {
    api();
  });

  it('redirects the root to the overview', async () => {
    const { router } = renderApp('/');

    expect(await screen.findByRole('heading', { level: 1, name: 'Overview' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/overview');
  });

  it('navigates from the side menu and updates the breadcrumb', async () => {
    const { router } = renderApp('/overview');

    await userEvent.click(await screen.findByRole('link', { name: 'Job log' }));

    expect(await screen.findByRole('heading', { level: 1, name: 'Job log' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/jobs');
    const breadcrumb = screen.getByRole('navigation', { name: 'Breadcrumb' });
    expect(within(breadcrumb).getByText('Operations')).toBeInTheDocument();
  });

  it('keeps the list selected on a nested page', async () => {
    api({ '/api/threads/7': () => jsonResponse(threadDetail()) });
    renderApp('/threads/7');

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Renewal quote for 50 seats' }),
    ).toBeInTheDocument();
    const item = screen.getByRole('link', { name: 'Threads' }).closest('li');
    expect(item).toHaveClass('ant-menu-item-selected');
  });

  it('opens the review queue from the side menu', async () => {
    api({ '/api/review': () => jsonResponse(reviewPage()) });
    const { router } = renderApp('/overview');

    await userEvent.click(await screen.findByRole('link', { name: 'Review queue' }));

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Review queue' }),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/review');
    expect(await screen.findByText('Question about invoices')).toBeInTheDocument();
  });

  it('shows a not-found page for unknown paths', async () => {
    renderApp('/nowhere');

    expect(await screen.findByRole('heading', { name: 'Page not found' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Back to overview' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Overview' })).toBeInTheDocument();
  });

  it('shows the signed-in user, environment and health', async () => {
    renderApp('/overview');

    expect(await screen.findByText('Ada Lovelace')).toBeInTheDocument();
    expect(screen.getByText('AL')).toBeInTheDocument();
    expect(screen.getByText('Admin')).toBeInTheDocument();
    expect(await screen.findByText('All systems operational')).toBeInTheDocument();
    expect(screen.getByText('Local · developer sign-in')).toBeInTheDocument();
    expect(await screen.findByText('API 0.1.0')).toBeInTheDocument();
  });

  it('signs out from the user menu', async () => {
    const fetchMock = api({ '/api/auth/logout': () => new Response(null, { status: 204 }) });
    const { router } = renderApp('/overview');

    await userEvent.click(await screen.findByRole('button', { name: /Ada Lovelace/ }));
    expect(await screen.findByText('ada@example.com')).toBeInTheDocument();
    await userEvent.click(screen.getByText('Sign out'));

    expect(await screen.findByRole('heading', { level: 1, name: 'Sign in' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login');
    const logout = fetchMock.mock.calls.find(([input]) => String(input) === '/api/auth/logout');
    expect(logout?.[1]).toMatchObject({ method: 'POST' });
  });

  it('remembers a collapsed sidebar', async () => {
    renderApp('/overview');

    await userEvent.click(await screen.findByRole('button', { name: 'Collapse sidebar' }));

    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toBeInTheDocument();
    expect(localStorage.getItem('ui.sider.collapsed')).toBe('1');
  });
});

describe('console layout without a session', () => {
  it('sends a visitor to the sign-in page and remembers the page', async () => {
    api({
      '/api/me': () => jsonResponse({ error: { code: 'unauthorized', details: [] } }, 401),
    });
    const { router } = renderApp('/jobs?status=failed');

    expect(await screen.findByRole('heading', { level: 1, name: 'Sign in' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login');
    expect(new URLSearchParams(router.state.location.search).get('next')).toBe(
      '/jobs?status=failed',
    );
    expect(screen.queryByRole('navigation', { name: 'Main navigation' })).not.toBeInTheDocument();
  });

  it('returns to the sign-in page when the session ends', async () => {
    api({
      '/api/overview': () => jsonResponse({ error: { code: 'unauthorized', details: [] } }, 401),
    });
    const { router } = renderApp('/overview');

    expect(await screen.findByRole('heading', { level: 1, name: 'Sign in' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login');
  });

  it('flags an unhealthy database', async () => {
    api({
      '/health': () =>
        jsonResponse({ status: 'unavailable', version: '0.1.0', database: 'unavailable' }, 503),
    });
    renderApp('/overview');

    expect(await screen.findByText('Database unavailable')).toBeInTheDocument();
  });

  it('explains when the API cannot be reached', async () => {
    const fetchMock = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'));
    vi.stubGlobal('fetch', fetchMock);
    renderApp('/overview');

    expect(
      await screen.findByRole('heading', { name: 'The console cannot start' }),
    ).toBeInTheDocument();
    expect(
      screen.getByText('The API could not be reached. Check that it is running.'),
    ).toBeInTheDocument();

    fetchMock.mockImplementation(async (input: RequestInfo | URL) =>
      String(input) === '/api/me' ? jsonResponse(ADMIN) : jsonResponse(HEALTHY),
    );
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Ada Lovelace')).toBeInTheDocument();
  });

  it('flags an unreachable API while signed in', async () => {
    api({
      '/health': () => {
        throw new TypeError('Failed to fetch');
      },
    });
    renderApp('/overview');

    expect(await screen.findByText('API unreachable')).toBeInTheDocument();
  });
});

describe('department navigation', () => {
  it('shows exactly four mail links for viewers', async () => {
    api({ '/api/me': () => jsonResponse({ ...ADMIN, role: 'viewer' }) });
    renderApp('/overview');
    const nav = await screen.findByRole('navigation', { name: 'Main navigation' });
    expect(
      within(nav)
        .getAllByRole('link')
        .map((link) => link.textContent),
    ).toEqual(['Overview', 'Threads', 'Daily digest', 'Weekly digest']);
  });

  it.each(['/settings', '/optimization', '/deliveries', '/jobs', '/review', '/excluded'])(
    'denies a direct viewer visit to %s without fetching its data',
    async (path) => {
      const fetchMock = api({ '/api/me': () => jsonResponse({ ...ADMIN, role: 'viewer' }) });
      renderApp(path);
      expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeInTheDocument();
      expect(
        fetchMock.mock.calls.every(([input]) =>
          ['/api/me', '/api/auth/config', '/health'].includes(String(input)),
        ),
      ).toBe(true);
    },
  );
});

it('clears old mail on logout and refetches after signing in as another user', async () => {
  let account = ADMIN;
  const fetchMock = api({
    '/api/me': () => jsonResponse(account),
    '/api/auth/logout': () => new Response(null, { status: 204 }),
    '/api/auth/login': () => {
      account = { ...ADMIN, id: 2, name: 'Bob', email: 'bob@example.com' };
      return jsonResponse(account);
    },
    '/api/customers': () => jsonResponse([]),
    '/api/categories': () => jsonResponse([]),
  });
  const { queryClient } = renderApp('/overview');
  await screen.findByRole('heading', { name: 'Overview', level: 1 });
  queryClient.setQueryData(['threads', 7], { body: 'Ada private mail' });
  await userEvent.click(screen.getByRole('button', { name: /Ada Lovelace/ }));
  await userEvent.click(screen.getByText('Sign out'));
  await screen.findByRole('heading', { name: 'Sign in', level: 1 });
  expect(queryClient.getQueryData(['threads', 7])).toBeUndefined();
  expect(screen.queryByText('Ada Lovelace')).not.toBeInTheDocument();
  const before = fetchMock.mock.calls.filter(([url]) =>
    String(url).startsWith('/api/overview'),
  ).length;
  await userEvent.type(screen.getByRole('textbox', { name: /email/i }), 'bob@example.com');
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }));
  await screen.findByText('Bob');
  expect(
    fetchMock.mock.calls.filter(([url]) => String(url).startsWith('/api/overview')).length,
  ).toBeGreaterThan(before);
  expect(queryClient.getQueryData(['threads', 7])).toBeUndefined();
});
