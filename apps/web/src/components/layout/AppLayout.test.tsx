import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { jsonResponse, mockFetch } from '@/test/fetch';
import { renderApp } from '@/test/renderApp';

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
    renderApp('/threads/42');

    expect(await screen.findByRole('heading', { level: 1, name: 'Thread' })).toBeInTheDocument();
    const item = screen.getByRole('link', { name: 'Threads' }).closest('li');
    expect(item).toHaveClass('ant-menu-item-selected');
  });

  it('shows the planned features of a page', async () => {
    renderApp('/settings');

    expect(await screen.findByText('Register groups and company domains')).toBeInTheDocument();
    expect(screen.getByText('In development')).toBeInTheDocument();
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
    renderApp('/overview');

    await userEvent.click(await screen.findByRole('button', { name: /Ada Lovelace/ }));
    expect(await screen.findByText('ada@example.com')).toBeInTheDocument();
    await userEvent.click(screen.getByText('Sign out'));

    expect(await screen.findByText('Not signed in')).toBeInTheDocument();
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
  it('shows a guest when the API answers 401', async () => {
    api({
      '/api/me': () => jsonResponse({ error: { code: 'not_authenticated', details: [] } }, 401),
    });
    renderApp('/overview');

    expect(await screen.findByText('Not signed in')).toBeInTheDocument();
  });

  it('flags an unhealthy database', async () => {
    api({
      '/health': () =>
        jsonResponse({ status: 'unavailable', version: '0.1.0', database: 'unavailable' }, 503),
    });
    renderApp('/overview');

    expect(await screen.findByText('Database unavailable')).toBeInTheDocument();
  });

  it('flags an unreachable API', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    renderApp('/overview');

    expect(await screen.findByText('API unreachable')).toBeInTheDocument();
  });
});
