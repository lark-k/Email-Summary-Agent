import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import i18n from '@/i18n';
import { exclusion, exclusionPage } from '@/test/digests';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS } from '@/test/overview';
import { renderApp } from '@/test/renderApp';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'admin', language: 'en' };

const BOUNCE = exclusion({
  id: 32,
  kind: 'system_notification',
  rule: 'bounce',
  detail: null,
  message: {
    id: 302,
    thread_id: null,
    subject: 'Undeliverable: Renewal quote',
    from_address: 'mailer-daemon@example.net',
    from_name: null,
    internal_date: '2026-11-12T04:00:00Z',
    groups: [],
  },
});

type Route = Parameters<typeof mockFetch>[0][string];

function api({
  list = ({ searchParams }) =>
    jsonResponse(
      searchParams.get('kind') === 'system_notification'
        ? exclusionPage([BOUNCE], 3)
        : exclusionPage([exclusion()]),
    ),
  allow = (_url, init) =>
    jsonResponse({
      message_ids: [301],
      thread_ids: [9],
      entry: {
        id: 5,
        target: JSON.parse(String(init.body)).target,
        value:
          JSON.parse(String(init.body)).target === 'sender' ? 'deals@ads.example' : 'ads.example',
        created_at: '2026-11-13T00:00:00Z',
      },
      created: true,
    }),
  role = 'admin',
  language = 'en',
}: { list?: Route; allow?: Route; role?: string; language?: string } = {}) {
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, role, language }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/settings/groups': () => jsonResponse(GROUPS),
    '/api/exclusions': list,
    '/api/exclusions/31/restore': () => jsonResponse({ message_ids: [301], thread_ids: [9] }),
    '/api/exclusions/31/allow': allow,
  });
}

const calls = (fetchMock: ReturnType<typeof api>, path: string) =>
  fetchMock.mock.calls
    .map(([input, init]) => ({ url: new URL(String(input), 'http://localhost'), init }))
    .filter(({ url }) => url.pathname === path)
    .map(({ url, init }) => ({
      method: init?.method ?? 'GET',
      query: Object.fromEntries(url.searchParams),
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    }));

const row = (text: string) => screen.getByText(text).closest('tr')!;

describe('excluded mail page', () => {
  it('lists ads first, with the rule that matched and counts for both kinds', async () => {
    const fetchMock = api();
    renderApp('/excluded');

    expect(await screen.findByRole('heading', { name: /1\s*ad/ })).toBeInTheDocument();
    const ad = row('Black Friday: 50% off');
    expect(within(ad).getByText('Ads Weekly')).toBeInTheDocument();
    expect(within(ad).getByText('deals@ads.example')).toBeInTheDocument();
    expect(within(ad).getByText('Blocked domain')).toBeInTheDocument();
    expect(within(ad).getByText('domain: ads.example')).toBeInTheDocument();
    expect(within(ad).getByText('Sales')).toBeInTheDocument();
    expect(within(ad).getByRole('link', { name: 'Open thread' })).toHaveAttribute(
      'href',
      '/threads/9',
    );

    const kinds = screen.getByRole('radiogroup', { name: 'Kind' });
    await waitFor(() => expect(kinds).toHaveTextContent('Ads1System notifications3'));
    expect(calls(fetchMock, '/api/exclusions').map((c) => c.query)).toEqual(
      expect.arrayContaining([
        { kind: 'marketing', page: '1', page_size: '20' },
        { kind: 'system_notification', page: '1', page_size: '1' },
      ]),
    );
  });

  it('opens with the kind, days and group of a digest link', async () => {
    const fetchMock = api();
    renderApp('/excluded?kind=system_notification&from=2026-11-12&to=2026-11-12&group=2');

    const bounce = await screen.findByText('Undeliverable: Renewal quote');
    expect(screen.getByRole('heading', { name: /3\s*system notifications/ })).toBeInTheDocument();
    expect(within(bounce.closest('tr')!).getByText('Bounce')).toBeInTheDocument();
    expect(within(bounce.closest('tr')!).getByRole('button', { name: /Restore/ })).toBeEnabled();
    expect(screen.queryByRole('button', { name: /Allow/ })).not.toBeInTheDocument();
    expect(calls(fetchMock, '/api/exclusions')[0]!.query).toEqual({
      kind: 'system_notification',
      group_id: '2',
      date_from: '2026-11-12',
      date_to: '2026-11-12',
      page: '1',
      page_size: '20',
    });
    expect(screen.getByRole('button', { name: /Clear \(2\)/ })).toBeInTheDocument();
  });

  it('switches between ads and system notifications', async () => {
    api();
    const { router } = renderApp('/excluded?page=2');
    await screen.findByText('Black Friday: 50% off');

    await userEvent.click(screen.getByText('System notifications'));

    await waitFor(() => expect(router.state.location.search).toBe('?kind=system_notification'));
    expect(await screen.findByText('Undeliverable: Renewal quote')).toBeInTheDocument();
  });

  it('restores a message after confirming', async () => {
    const fetchMock = api();
    renderApp('/excluded');
    await screen.findByText('Black Friday: 50% off');

    await userEvent.click(
      within(row('Black Friday: 50% off')).getByRole('button', { name: /Restore/ }),
    );
    const confirm = await screen.findByRole('tooltip');
    expect(confirm).toHaveTextContent('Other mail from the sender stays excluded.');
    await userEvent.click(within(confirm).getByRole('button', { name: 'Restore' }));

    expect(
      await screen.findByText('Restored. The thread is classified again on the next run.'),
    ).toBeInTheDocument();
    expect(calls(fetchMock, '/api/exclusions/31/restore')).toEqual([
      { method: 'POST', query: {}, body: undefined },
    ]);
  });

  it('allow-lists the sender and explains when other mail follows', async () => {
    const fetchMock = api();
    renderApp('/excluded');
    await screen.findByText('Black Friday: 50% off');

    await userEvent.click(
      within(row('Black Friday: 50% off')).getByRole('button', { name: /Allow/ }),
    );
    await userEvent.click(
      await screen.findByRole('menuitem', { name: /Allow sender deals@ads.example/ }),
    );

    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Allow-list the sender deals@ads.example?');
    expect(dialog).toHaveTextContent('once that configuration is activated in Settings');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Allow and restore' }));

    expect(
      await screen.findByText(
        'deals@ads.example was added to the allow list and this message was restored.',
      ),
    ).toBeInTheDocument();
    expect(calls(fetchMock, '/api/exclusions/31/allow')).toEqual([
      { method: 'POST', query: {}, body: { target: 'sender' } },
    ]);
  });

  it('says so when the domain was already allowed', async () => {
    api({
      allow: () =>
        jsonResponse({
          message_ids: [301],
          thread_ids: [9],
          entry: {
            id: 4,
            target: 'domain',
            value: 'ads.example',
            created_at: '2026-11-01T00:00:00Z',
          },
          created: false,
        }),
    });
    renderApp('/excluded');
    await screen.findByText('Black Friday: 50% off');

    await userEvent.click(
      within(row('Black Friday: 50% off')).getByRole('button', { name: /Allow/ }),
    );
    await userEvent.click(
      await screen.findByRole('menuitem', { name: /Allow domain ads.example/ }),
    );
    await userEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Allow and restore' }),
    );

    expect(
      await screen.findByText(
        'ads.example is already on the allow list; this message was restored.',
      ),
    ).toBeInTheDocument();
  });

  it('lets viewers look but not change anything', async () => {
    api({ role: 'viewer' });
    renderApp('/excluded');
    await screen.findByText('Black Friday: 50% off');

    const ad = row('Black Friday: 50% off');
    expect(within(ad).getByRole('button', { name: /Restore/ })).toBeDisabled();
    expect(within(ad).getByRole('button', { name: /Allow/ })).toBeDisabled();
  });

  it('explains an empty list', async () => {
    api({ list: () => jsonResponse(exclusionPage([])) });
    renderApp('/excluded');

    expect(await screen.findByText('No ads were excluded')).toBeInTheDocument();
  });

  it('is translated in Chinese', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api({ language: 'zh-CN' });
    renderApp('/excluded');

    expect(await screen.findByText('黑名单域名')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /1\s*封广告/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /加白名单/ })).toBeInTheDocument();
  });
});
