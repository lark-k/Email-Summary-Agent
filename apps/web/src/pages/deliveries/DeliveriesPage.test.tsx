import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import i18n from '@/i18n';
import { digestIssue, issueDetail, issuePage, RECIPIENT_RULES } from '@/test/digests';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { renderApp } from '@/test/renderApp';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'admin', language: 'en' };

type Route = Parameters<typeof mockFetch>[0][string];

function api({
  issues = () => jsonResponse(issuePage()),
  resend = () => jsonResponse(digestIssue({ id: 23, revision: 2, status: 'finalized' }), 202),
  role = 'admin',
  language = 'en',
}: { issues?: Route; resend?: Route; role?: string; language?: string } = {}) {
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, role, language }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/settings/recipient-rules': () => jsonResponse(RECIPIENT_RULES),
    '/api/digests': issues,
    '/api/digests/21': () => jsonResponse(issueDetail()),
    '/api/digests/21/resend': resend,
  });
}

const requests = (fetchMock: ReturnType<typeof api>, path = '/api/digests') =>
  fetchMock.mock.calls
    .map(([input, init]) => ({ url: new URL(String(input), 'http://localhost'), init }))
    .filter(({ url }) => url.pathname === path)
    .map(({ url, init }) => ({
      method: init?.method ?? 'GET',
      query: Object.fromEntries(
        [...new Set(url.searchParams.keys())].map((key) => {
          const values = url.searchParams.getAll(key);
          return [key, values.length > 1 ? values : values[0]!];
        }),
      ),
    }));

const row = (text: string) => screen.getByText(text).closest('tr')!;

describe('deliveries page', () => {
  it('lists issued digests with their status and recipients', async () => {
    const fetchMock = api();
    renderApp('/deliveries');

    expect(await screen.findByRole('heading', { name: /2\s*digests/ })).toBeInTheDocument();
    const daily = row('Sales daily');
    expect(within(daily).getByText('Thu, Nov 12, 2026')).toBeInTheDocument();
    expect(within(daily).getByText('Daily')).toBeInTheDocument();
    expect(within(daily).getByText('English')).toBeInTheDocument();
    expect(within(daily).getByText('v1')).toBeInTheDocument();
    expect(within(daily).getByText('Sent')).toBeInTheDocument();
    expect(within(daily).getByText('1 of 2 sent')).toBeInTheDocument();
    expect(within(daily).getByText('1 not delivered')).toBeInTheDocument();

    const weekly = row('Support weekly');
    expect(within(weekly).getByText('Nov 2 – Nov 8, 2026')).toBeInTheDocument();
    expect(within(weekly).getByText('Sending')).toBeInTheDocument();
    expect(within(weekly).getByText('Chinese')).toBeInTheDocument();
    expect(within(weekly).getByRole('button', { name: /Resend/ })).toBeDisabled();

    expect(requests(fetchMock)).toEqual([{ method: 'GET', query: { page: '1', page_size: '20' } }]);
  });

  it('shows every recipient of a digest with errors and provider ids', async () => {
    api();
    renderApp('/deliveries');
    await screen.findByText('Sales daily');

    await userEvent.click(within(row('Sales daily')).getByRole('button', { name: /expand/i }));

    const recipients = await screen.findByRole('table', { name: 'Recipients' });
    expect(within(recipients).getByText('ops@example.com')).toBeInTheDocument();
    expect(within(recipients).getByText('<m1@mail.example>')).toBeInTheDocument();
    const failed = within(recipients).getByText('lead@example.com').closest('tr')!;
    expect(within(failed).getByText('Failed')).toBeInTheDocument();
    expect(within(failed).getByText('3')).toBeInTheDocument();
    expect(within(failed).getByText('smtp_rejected')).toBeInTheDocument();
    expect(within(failed).getByText('550 mailbox unavailable')).toBeInTheDocument();
  });

  it('resends a digest as a new revision after confirming', async () => {
    const fetchMock = api();
    renderApp('/deliveries');
    await screen.findByText('Sales daily');

    await userEvent.click(within(row('Sales daily')).getByRole('button', { name: /Resend/ }));
    const confirm = await screen.findByRole('tooltip');
    expect(confirm).toHaveTextContent('Resend this digest?');
    expect(confirm).toHaveTextContent('Revision v2 is built from the current mail and rule');
    await userEvent.click(within(confirm).getByRole('button', { name: 'Resend' }));

    expect(await screen.findByText('Revision v2 is queued for sending.')).toBeInTheDocument();
    expect(requests(fetchMock, '/api/digests/21/resend')).toEqual([{ method: 'POST', query: {} }]);
    await waitFor(() => expect(requests(fetchMock)).toHaveLength(2));
  });

  it('explains why an older revision cannot be resent', async () => {
    api({
      issues: () =>
        jsonResponse(
          issuePage({
            items: [digestIssue({ id: 23, revision: 2, status: 'failed' }), digestIssue()],
          }),
        ),
    });
    renderApp('/deliveries');
    await screen.findByText('v2');

    const older = screen.getByText('v1').closest('tr')!;
    const resend = within(older).getByRole('button', { name: /Resend/ });
    expect(resend).toBeDisabled();
    await userEvent.hover(resend.parentElement!);
    expect(
      await screen.findByText('Only the latest revision of a digest can be resent.'),
    ).toBeInTheDocument();
    expect(
      within(screen.getByText('v2').closest('tr')!).getByRole('button', { name: /Resend/ }),
    ).toBeEnabled();
  });

  it('lets viewers look but not resend', async () => {
    api({ role: 'viewer' });
    renderApp('/deliveries');
    await screen.findByText('Sales daily');

    expect(within(row('Sales daily')).getByRole('button', { name: /Resend/ })).toBeDisabled();
  });

  it('opens the email exactly as it was sent', async () => {
    api();
    renderApp('/deliveries');
    await screen.findByText('Sales daily');

    await userEvent.click(within(row('Sales daily')).getByRole('button', { name: /Email/ }));

    const drawer = await screen.findByRole('dialog');
    expect(await within(drawer).findByText('Daily digest · Nov 12')).toBeInTheDocument();
    const frame = within(drawer).getByTitle('The digest email as sent');
    expect(frame).toHaveAttribute('sandbox', '');
    expect(frame).toHaveAttribute('srcdoc', '<h1>Daily digest</h1><p>2 threads</p>');
    expect(within(drawer).getByText('0123456789ab')).toBeInTheDocument();

    await userEvent.click(within(drawer).getByText('Plain text'));
    expect(within(drawer).getByText(/Daily digest\s+2 threads/)).toBeInTheDocument();
  });

  it('reads the filters from the address and offers to clear an empty result', async () => {
    const fetchMock = api({ issues: () => jsonResponse(issuePage({ items: [], total: 0 })) });
    const { router } = renderApp(
      '/deliveries?period=daily&rule=1&status=failed&from=2026-11-01&to=2026-11-12&page=2',
    );

    expect(await screen.findByText('No digests match these filters')).toBeInTheDocument();
    expect(requests(fetchMock)[0]!.query).toEqual({
      period: 'daily',
      rule_id: '1',
      status: 'failed',
      date_from: '2026-11-01',
      date_to: '2026-11-12',
      page: '2',
      page_size: '20',
    });
    expect(screen.getByRole('button', { name: /Clear \(4\)/ })).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    await waitFor(() => expect(router.state.location.search).toBe(''));
    expect(await screen.findByText('No digests issued yet')).toBeInTheDocument();
  });

  it('shows a failed load in place', async () => {
    api({ issues: () => jsonResponse({ error: { code: 'internal_error', details: [] } }, 500) });
    renderApp('/deliveries');

    expect(
      await screen.findByRole('heading', { name: 'The deliveries could not be loaded' }),
    ).toBeInTheDocument();
  });

  it('is translated in Chinese', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api({ language: 'zh-CN' });
    renderApp('/deliveries');

    expect(await screen.findByText('已发送 1 / 2')).toBeInTheDocument();
    expect(screen.getByText('发送中')).toBeInTheDocument();
    expect(screen.getByText('2026年11月12日 周四')).toBeInTheDocument();
  });
});
