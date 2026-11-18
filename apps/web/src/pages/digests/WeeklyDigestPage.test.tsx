import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import i18n from '@/i18n';
import { weeklyDigest } from '@/test/digests';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS } from '@/test/overview';
import { renderApp } from '@/test/renderApp';
import { CATEGORIES, CUSTOMERS } from '@/test/threads';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'viewer', language: 'en' };

type Route = Parameters<typeof mockFetch>[0][string];

function api(weekly: Route = () => jsonResponse(weeklyDigest()), language = 'en') {
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, language }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/settings/groups': () => jsonResponse(GROUPS),
    '/api/categories': () => jsonResponse(CATEGORIES),
    '/api/customers': () => jsonResponse(CUSTOMERS),
    '/api/digests/weekly': weekly,
  });
}

const requests = (fetchMock: ReturnType<typeof api>) =>
  fetchMock.mock.calls
    .map(([input]) => new URL(String(input), 'http://localhost'))
    .filter((url) => url.pathname === '/api/digests/weekly')
    .map((url) => {
      const query: Record<string, string | string[]> = {};
      for (const key of new Set(url.searchParams.keys())) {
        const values = url.searchParams.getAll(key);
        query[key] = values.length > 1 ? values : values[0]!;
      }
      return query;
    });

describe('weekly digest page', () => {
  it('compares the week with the one before', async () => {
    api();
    renderApp('/digests/weekly');

    const total = (await screen.findByText('Threads this week')).closest('section')!;
    expect(total).toHaveTextContent('5');
    expect(within(total).getByText('+2 vs. previous week')).toBeInTheDocument();
    expect(within(total).getByText('3 in the previous week')).toBeInTheDocument();
    expect(screen.getByText('Nov 2 – Nov 8, 2026')).toBeInTheDocument();

    const comparison = screen.getByRole('region', { name: 'Week over week' });
    const rows = within(comparison).getAllByRole('row').slice(1);
    expect(rows.map((row) => row.textContent)).toEqual([
      'Quote( Extend)31+2',
      'Quote( New)02−2',
      'Demo22±0',
    ]);
    expect(
      within(comparison).getByText('1 more category had no threads in either week.'),
    ).toBeInTheDocument();
  });

  it('lists the high-priority threads still waiting for a reply', async () => {
    api();
    renderApp('/digests/weekly');

    const waiting = await screen.findByRole('region', { name: 'Still waiting for a reply' });
    expect(
      within(waiting).getByRole('link', { name: 'Renewal quote for 50 seats' }),
    ).toHaveAttribute('href', '/threads/7');
    expect(within(waiting).getByText('Quote( Extend)')).toBeInTheDocument();
    expect(within(waiting).getByText('Northwind Traders')).toBeInTheDocument();
  });

  it('takes any day of a week as that week and steps between weeks', async () => {
    const fetchMock = api();
    const { router } = renderApp('/digests/weekly?week=2026-11-05&group=2');

    await screen.findByText('Threads this week');
    expect(requests(fetchMock)).toEqual([{ week: '2026-11-02', group_id: '2' }]);

    await userEvent.click(screen.getByRole('button', { name: 'Previous week' }));
    await waitFor(() => expect(router.state.location.search).toBe('?week=2026-10-26&group=2'));
    expect(requests(fetchMock).at(-1)).toEqual({ week: '2026-10-26', group_id: '2' });

    const excluded = screen.getByRole('region', { name: 'Excluded' });
    expect(within(excluded).getByRole('link', { name: /Ads\s*6/ })).toHaveAttribute(
      'href',
      '/excluded?group=2&from=2026-11-02&to=2026-11-08',
    );
  });

  it('scopes the week to a customer, keeping the week and group', async () => {
    const fetchMock = api(({ searchParams }) =>
      jsonResponse(
        weeklyDigest({
          scope: {
            group: null,
            category: null,
            customer: searchParams.get('customer_id') === '2' ? { id: 2, name: 'Fabrikam' } : null,
            unassigned: searchParams.get('unassigned') === 'true',
          },
        }),
      ),
    );
    const { router } = renderApp('/digests/weekly?week=2026-11-02&group=2&customer=unassigned');
    const period = await screen.findByText('Nov 2 – Nov 8, 2026');
    expect(period.parentElement).toHaveTextContent(/Unassigned/);
    expect(requests(fetchMock)).toEqual([
      { week: '2026-11-02', group_id: '2', unassigned: 'true' },
    ]);
    expect(screen.getByRole('button', { name: /Clear \(2\)/ })).toBeInTheDocument();

    await userEvent.click(screen.getByRole('combobox', { name: 'Customer' }));
    await userEvent.click(await screen.findByTitle('Fabrikam'));

    await waitFor(() =>
      expect(router.state.location.search).toBe('?week=2026-11-02&group=2&customer=2'),
    );
    expect(requests(fetchMock).at(-1)).toEqual({
      week: '2026-11-02',
      group_id: '2',
      customer_id: '2',
    });
    await waitFor(() =>
      expect(screen.getByText('Nov 2 – Nov 8, 2026').parentElement).toHaveTextContent(/Fabrikam/),
    );
  });

  it('explains a list hidden by a priority filter without high', async () => {
    const fetchMock = api(() => jsonResponse(weeklyDigest({ unreplied_high: [] })));
    const { router } = renderApp('/digests/weekly?week=2026-11-02&priority=low');

    expect(
      await screen.findByText('The list is hidden by the priority filter'),
    ).toBeInTheDocument();
    expect(requests(fetchMock)).toEqual([{ week: '2026-11-02', priority: 'low' }]);
    await userEvent.click(screen.getByRole('button', { name: 'Show all priorities' }));
    await waitFor(() => expect(router.state.location.search).toBe('?week=2026-11-02'));
  });

  it('says so when every high-priority thread got a reply', async () => {
    api(() => jsonResponse(weeklyDigest({ unreplied_high: [] })));
    renderApp('/digests/weekly');

    expect(await screen.findByText('Every high-priority thread got a reply')).toBeInTheDocument();
  });

  it('is translated in Chinese', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api(undefined, 'zh-CN');
    renderApp('/digests/weekly');

    expect(await screen.findByText('较上周 +2')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: '仍在等待回复' })).toBeInTheDocument();
    expect(screen.getByText('11月2日 – 2026年11月8日').parentElement).toHaveTextContent(/全部客户/);
    expect(screen.getByRole('combobox', { name: '客户' })).toBeInTheDocument();
  });
});
