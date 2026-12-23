import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS, overviewFixture } from '@/test/overview';
import { renderApp } from '@/test/renderApp';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'admin', language: 'en' };
const UNAUTHORIZED = { error: { code: 'unauthorized', details: [] } };

function api({
  signedIn = false,
  mode = 'dev',
  login = () => jsonResponse(PROFILE),
}: { signedIn?: boolean; mode?: string; login?: () => Response } = {}) {
  return mockFetch({
    '/api/me': () => (signedIn ? jsonResponse(PROFILE) : jsonResponse(UNAUTHORIZED, 401)),
    '/api/auth/config': () => jsonResponse({ mode }),
    '/api/auth/login': login,
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/overview': () => jsonResponse(overviewFixture()),
    '/api/settings/groups': () => jsonResponse(GROUPS),
  });
}

const logins = (fetchMock: ReturnType<typeof api>) =>
  fetchMock.mock.calls.filter(([input]) => String(input) === '/api/auth/login');

describe('sign-in page', () => {
  it('signs in and returns to the page that was asked for', async () => {
    const fetchMock = api();
    const { router } = renderApp('/jobs?status=failed');

    await userEvent.type(await screen.findByLabelText('Email'), '  Ada@Example.com ');
    await userEvent.click(screen.getByRole('button', { name: /Continue/ }));

    expect(await screen.findByRole('heading', { level: 1, name: 'Job log' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/jobs');
    expect(router.state.location.search).toBe('?status=failed');
    const [, init] = logins(fetchMock)[0]!;
    expect(init).toMatchObject({ method: 'POST' });
    expect(JSON.parse(String(init?.body))).toEqual({ email: 'Ada@Example.com' });
  });

  it('goes to the overview without a page to return to', async () => {
    api();
    const { router } = renderApp('/login');

    await userEvent.type(await screen.findByLabelText('Email'), 'ada@example.com{Enter}');

    expect(await screen.findByRole('heading', { level: 1, name: 'Overview' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/overview');
  });

  it('explains an unknown account on the form', async () => {
    api({ login: () => jsonResponse({ error: { code: 'login_failed', details: [] } }, 401) });
    renderApp('/login');

    await userEvent.type(await screen.findByLabelText('Email'), 'nobody@example.com{Enter}');

    expect(await screen.findByText('This account is unknown or disabled.')).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1, name: 'Sign in' })).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText('Email'), 'x');
    expect(screen.queryByText('This account is unknown or disabled.')).not.toBeInTheDocument();
  });

  it('checks the address before sending it', async () => {
    const fetchMock = api();
    renderApp('/login');

    await userEvent.click(await screen.findByRole('button', { name: /Continue/ }));
    expect(await screen.findByText('Enter your email address.')).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText('Email'), 'not-an-address{Enter}');
    expect(await screen.findByText('Enter a valid email address.')).toBeInTheDocument();
    expect(logins(fetchMock)).toHaveLength(0);
  });

  it('moves a signed-in user on', async () => {
    api({ signedIn: true });
    const { router } = renderApp('/login?next=%2Fsettings');

    expect(await screen.findByRole('heading', { level: 1, name: 'Settings' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/settings');
  });

  it('ignores a next address on another site', async () => {
    api({ signedIn: true });
    const { router } = renderApp('/login?next=%2F%2Fevil.example');

    await waitFor(() => expect(router.state.location.pathname).toBe('/overview'));
  });

  it('shows the environment and the sample digest', async () => {
    api();
    renderApp('/login');

    expect(await screen.findByText('Local · developer sign-in')).toBeInTheDocument();
    expect(await screen.findByText('API 0.1.0')).toBeInTheDocument();
    expect(screen.getByRole('complementary', { name: 'About the console' })).toBeInTheDocument();
    expect(screen.queryByText('email-digest users add')).not.toBeInTheDocument();
  });

  it('labels the form and lists how sign-in works', async () => {
    api();
    renderApp('/login');

    expect(await screen.findByText('Admin console')).toBeInTheDocument();
    const trust = screen.getByRole('list', { name: 'About signing in' });
    expect(
      within(trust)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual([
      'Registered onlyUnknown emails are refused',
      'Sessions expireSign in again afterwards',
      'Three rolesAdmins, annotators and viewers',
    ]);
  });

  it('has no form when Google sign-in is configured', async () => {
    api({ mode: 'google' });
    renderApp('/login');

    expect(await screen.findByRole('link', { name: /Continue with Google/ })).toHaveAttribute(
      'href',
      '/api/auth/google/start?next=%2Foverview',
    );
    expect(screen.queryByLabelText('Email')).not.toBeInTheDocument();
    expect(screen.getByText('Google Workspace sign-in')).toBeInTheDocument();
  });
});
