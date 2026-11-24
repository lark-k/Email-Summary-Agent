import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import i18n from '@/i18n';
import { dailyDigest, digestItem } from '@/test/digests';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS } from '@/test/overview';
import { renderApp } from '@/test/renderApp';
import { CATEGORIES, CUSTOMERS } from '@/test/threads';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'viewer', language: 'en' };

type Route = Parameters<typeof mockFetch>[0][string];

function api(daily: Route = () => jsonResponse(dailyDigest()), language = 'en') {
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, language }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/settings/groups': () => jsonResponse(GROUPS),
    '/api/categories': () => jsonResponse(CATEGORIES),
    '/api/customers': () => jsonResponse(CUSTOMERS),
    '/api/digests/daily': daily,
  });
}

/** The query of every daily digest request, in order; repeated keys become arrays. */
const requests = (fetchMock: ReturnType<typeof api>) =>
  fetchMock.mock.calls
    .map(([input]) => new URL(String(input), 'http://localhost'))
    .filter((url) => url.pathname === '/api/digests/daily')
    .map((url) => {
      const query: Record<string, string | string[]> = {};
      for (const key of new Set(url.searchParams.keys())) {
        const values = url.searchParams.getAll(key);
        query[key] = values.length > 1 ? values : values[0]!;
      }
      return query;
    });

describe('daily digest page', () => {
  it('lists the threads by priority, then by category, as the email does', async () => {
    const fetchMock = api();
    renderApp('/digests/daily');

    const high = await screen.findByRole('region', { name: 'High priority' });
    expect(within(high).getByText('1 thread')).toBeInTheDocument();
    expect(within(high).getByRole('heading', { name: /Quote\( Extend\)/ })).toBeInTheDocument();
    expect(within(high).getByRole('link', { name: 'Renewal quote for 50 seats' })).toHaveAttribute(
      'href',
      '/threads/7',
    );
    expect(within(high).getByText('Northwind Traders')).toBeInTheDocument();
    expect(within(high).getByText('Asks for a renewal quote for 50 seats.')).toBeInTheDocument();
    expect(within(high).getByText('Sales')).toBeInTheDocument();

    const low = screen.getByRole('region', { name: 'Low priority' });
    expect(within(low).getByText('Fabrikam')).toBeInTheDocument();
    expect(within(low).getByText('In progress')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Medium priority' })).not.toBeInTheDocument();

    expect(screen.getByText('Thursday, November 12, 2026')).toBeInTheDocument();
    expect(screen.getByText('Business days in Asia/Shanghai')).toBeInTheDocument();
    expect(screen.getByText('Threads in this digest').closest('section')).toHaveTextContent('2');
    expect(requests(fetchMock)).toEqual([{}]);
  });

  it('shows an ask and a key-customer mark, and skips a blank ask', async () => {
    api(() =>
      jsonResponse(
        dailyDigest({
          sections: [
            {
              priority: 'high',
              categories: [
                {
                  category: 'quote_extend',
                  name: 'Quote( Extend)',
                  items: [
                    digestItem({ ask: 'A price for 50 seats', key_customer: true }),
                    digestItem({
                      thread_id: 9,
                      subject: 'Other request',
                      customer: 'Contoso',
                      ask: '   ',
                      key_customer: false,
                      summary_en: 'A separate request.',
                    }),
                  ],
                },
              ],
            },
          ],
        }),
      ),
    );
    renderApp('/digests/daily');

    const marked = (
      await screen.findByRole('link', { name: 'Renewal quote for 50 seats' })
    ).closest('li');
    const plain = screen.getByRole('link', { name: 'Other request' }).closest('li');
    expect(marked).toHaveTextContent('Asks for: A price for 50 seats');
    expect(within(marked!).getByLabelText('Key customer')).toBeInTheDocument();
    expect(plain).not.toHaveTextContent('Asks for:');
    expect(within(plain!).queryByLabelText('Key customer')).not.toBeInTheDocument();
  });

  it('links the excluded counts to the excluded list for the same day and group', async () => {
    api();
    renderApp('/digests/daily?date=2026-11-12&group=2');

    const excluded = await screen.findByRole('region', { name: 'Excluded' });
    expect(within(excluded).getByRole('link', { name: /Ads\s*4/ })).toHaveAttribute(
      'href',
      '/excluded?group=2&from=2026-11-12&to=2026-11-12',
    );
    expect(
      within(excluded).getByRole('link', { name: /System notifications\s*1/ }),
    ).toHaveAttribute(
      'href',
      '/excluded?kind=system_notification&group=2&from=2026-11-12&to=2026-11-12',
    );
  });

  it('reads the day and scope from the address', async () => {
    const fetchMock = api();
    renderApp('/digests/daily?date=2026-11-10&group=1&category=demo&priority=high&priority=low');

    await screen.findByRole('region', { name: 'High priority' });
    expect(requests(fetchMock)).toEqual([
      { date: '2026-11-10', group_id: '1', category: 'demo', priority: ['high', 'low'] },
    ]);
    expect(screen.getByRole('note')).toHaveTextContent(
      'Showing High, Low priority only. The counts beside the list cover every priority',
    );
    expect(screen.getByRole('button', { name: /Clear \(3\)/ })).toBeInTheDocument();
  });

  it('steps to the previous day and focuses a category from its count', async () => {
    const fetchMock = api();
    const { router } = renderApp('/digests/daily?date=2026-11-12');
    await screen.findByRole('region', { name: 'High priority' });

    await userEvent.click(screen.getByRole('button', { name: 'Previous day' }));
    await waitFor(() => expect(router.state.location.search).toBe('?date=2026-11-11'));
    expect(requests(fetchMock).at(-1)).toEqual({ date: '2026-11-11' });

    const categories = screen.getByRole('region', { name: 'By category' });
    expect(
      within(categories).getByText('2 of 4 categories have threads · pick one to focus'),
    ).toBeInTheDocument();
    await userEvent.click(within(categories).getByRole('button', { name: /Demo/ }));
    await waitFor(() =>
      expect(router.state.location.search).toBe('?date=2026-11-11&category=demo'),
    );
    expect(within(categories).getByRole('button', { name: /Demo/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    await userEvent.click(screen.getByRole('button', { name: /Clear \(1\)/ }));
    await waitFor(() => expect(router.state.location.search).toBe('?date=2026-11-11'));
  });

  it('narrows to a customer with the group, and the counts follow', async () => {
    const fetchMock = api(({ searchParams }) =>
      jsonResponse(
        searchParams.get('customer_id') === '1'
          ? dailyDigest({
              scope: {
                group: null,
                category: null,
                customer: { id: 1, name: 'Northwind Traders' },
                unassigned: false,
              },
              sections: dailyDigest().sections.slice(0, 1),
              total: 1,
            })
          : dailyDigest(),
      ),
    );
    const { router } = renderApp('/digests/daily?date=2026-11-12');
    const day = await screen.findByText('Thursday, November 12, 2026');
    expect(day.parentElement).toHaveTextContent(/All groups\s*All customers\s*All categories/);

    await userEvent.click(screen.getByRole('combobox', { name: 'Customer' }));
    await userEvent.click(await screen.findByTitle('Northwind Traders'));

    await waitFor(() => expect(router.state.location.search).toBe('?date=2026-11-12&customer=1'));
    expect(requests(fetchMock).at(-1)).toEqual({ date: '2026-11-12', customer_id: '1' });
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: 'Low priority' })).not.toBeInTheDocument(),
    );
    expect(screen.getByText('Thursday, November 12, 2026').parentElement).toHaveTextContent(
      /All groups\s*Northwind Traders\s*All categories/,
    );
    expect(screen.getByText('Threads in this digest').closest('section')).toHaveTextContent('1');

    await userEvent.click(screen.getByRole('button', { name: /Clear \(1\)/ }));
    await waitFor(() => expect(router.state.location.search).toBe('?date=2026-11-12'));
  });

  it('shows the unassigned threads and says when there are none', async () => {
    const fetchMock = api(() =>
      jsonResponse(
        dailyDigest({
          scope: { group: null, category: null, customer: null, unassigned: true },
          sections: [],
          total: 0,
        }),
      ),
    );
    renderApp('/digests/daily?date=2026-11-12&group=1&customer=unassigned');

    expect(await screen.findByText('No customer mail on this day')).toBeInTheDocument();
    expect(
      screen.getByText('Nothing in this scope. Try another group, customer or category.'),
    ).toBeInTheDocument();
    expect(requests(fetchMock)).toEqual([
      { date: '2026-11-12', group_id: '1', unassigned: 'true' },
    ]);
    expect(screen.getByText('Thursday, November 12, 2026').parentElement).toHaveTextContent(
      /Unassigned/,
    );
  });

  it('explains when the priority filter hides every thread of the day', async () => {
    api(() => jsonResponse(dailyDigest({ sections: [] })));
    const { router } = renderApp('/digests/daily?date=2026-11-12&priority=medium');

    expect(await screen.findByText('No threads at the selected priority')).toBeInTheDocument();
    expect(screen.getByText('The digest has 2 threads at other priorities.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Show all priorities' }));
    await waitFor(() => expect(router.state.location.search).toBe('?date=2026-11-12'));
  });

  it('says so when a day has no customer mail', async () => {
    api(() => jsonResponse(dailyDigest({ sections: [], total: 0 })));
    renderApp('/digests/daily?date=2026-11-08');

    expect(await screen.findByText('No customer mail on this day')).toBeInTheDocument();
  });

  it('shows a failed load in place and retries', async () => {
    let fail = true;
    api(() =>
      fail
        ? jsonResponse({ error: { code: 'internal_error', details: [] } }, 500)
        : jsonResponse(dailyDigest()),
    );
    renderApp('/digests/daily');

    expect(
      await screen.findByRole('heading', { name: 'The daily digest could not be loaded' }),
    ).toBeInTheDocument();
    fail = false;
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('region', { name: 'High priority' })).toBeInTheDocument();
  });

  it('is translated in Chinese, keeping category names in English', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api(undefined, 'zh-CN');
    renderApp('/digests/daily');

    const high = await screen.findByRole('region', { name: '高优先级' });
    expect(within(high).getByText('询问 50 个席位的续费报价。')).toBeInTheDocument();
    expect(within(high).getByRole('heading', { name: /Quote\( Extend\)/ })).toBeInTheDocument();
    expect(within(high).getByText('1 个会话')).toBeInTheDocument();
    expect(screen.getByText('本期会话')).toBeInTheDocument();
  });
});
