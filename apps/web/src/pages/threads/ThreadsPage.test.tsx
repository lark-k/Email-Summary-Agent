import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import i18n from '@/i18n';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS } from '@/test/overview';
import { renderApp } from '@/test/renderApp';
import {
  CATEGORIES,
  CUSTOMERS,
  threadDetail,
  threadPage,
  threadSummary,
  WIDE_CATEGORY_SCORES,
} from '@/test/threads';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'viewer', language: 'en' };
const FIRST_PAGE = { sort: 'last_customer_message_at', order: 'desc', page: '1', page_size: '20' };

type Route = Parameters<typeof mockFetch>[0][string];

function api(threads: Route = () => jsonResponse(threadPage()), language = 'en') {
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, language }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/settings/groups': () => jsonResponse(GROUPS),
    '/api/categories': () => jsonResponse(CATEGORIES),
    '/api/customers': () => jsonResponse(CUSTOMERS),
    '/api/threads': threads,
    '/api/threads/7': () => jsonResponse(threadDetail()),
  });
}

/** The query of every list request, in order; repeated keys become arrays. */
const requests = (fetchMock: ReturnType<typeof api>) =>
  fetchMock.mock.calls
    .map(([input]) => new URL(String(input), 'http://localhost'))
    .filter((url) => url.pathname === '/api/threads')
    .map((url) => {
      const query: Record<string, string | string[]> = {};
      for (const key of new Set(url.searchParams.keys())) {
        const values = url.searchParams.getAll(key);
        query[key] = values.length > 1 ? values : values[0]!;
      }
      return query;
    });

const rows = () => screen.getAllByRole('row').slice(1);

describe('threads page', () => {
  it('lists threads with their category, priority, status and confidence', async () => {
    const fetchMock = api();
    renderApp('/threads');

    const quote = await screen.findByRole('link', { name: 'Renewal quote for 50 seats' });
    expect(quote).toHaveAttribute('href', '/threads/7');
    expect(screen.getByRole('heading', { name: /2\s*threads/ })).toBeInTheDocument();
    expect(screen.getByText('Latest customer mail first')).toBeInTheDocument();

    const [first, second] = rows();
    expect(within(first!).getAllByText('Northwind Traders')).toHaveLength(2);
    expect(within(first!).getByText('Asks for a renewal quote for 50 seats.')).toBeInTheDocument();
    expect(within(first!).getByText('Quote( Extend)')).toBeInTheDocument();
    expect(within(first!).getByText('High')).toBeInTheDocument();
    expect(within(first!).getByText('New')).toBeInTheDocument();
    expect(within(first!).getByText('92%')).toBeInTheDocument();
    expect(within(first!).getByText('Confidence only')).toBeInTheDocument();
    expect(within(first!).getByText('Sales')).toBeInTheDocument();
    expect(within(first!).getByText('3 messages')).toBeInTheDocument();
    expect(within(second!).getByText('Replied')).toBeInTheDocument();
    expect(within(second!).getByLabelText('Needs review')).toBeInTheDocument();
    expect(screen.getByText('1–2 of 2')).toBeInTheDocument();

    expect(requests(fetchMock)).toEqual([FIRST_PAGE]);
  });

  it('shows only the three highest category probabilities in the list', async () => {
    api(() =>
      jsonResponse(
        threadPage({ items: [threadSummary({ category_scores: WIDE_CATEGORY_SCORES })] }),
      ),
    );
    renderApp('/threads');

    const chart = within(await screen.findByRole('group', { name: 'Category probabilities' }));
    expect(await chart.findByText('Quote( Extend)')).toBeInTheDocument();
    expect(chart.getByText('35%')).toBeInTheDocument();
    expect(chart.getByText('20%')).toBeInTheDocument();
    expect(chart.getAllByRole('listitem')).toHaveLength(3);
    expect(chart.queryByRole('button')).not.toBeInTheDocument();
  });

  it('shows the assigned customer, and Unassigned while the rules disagree', async () => {
    api();
    renderApp('/threads');
    await screen.findByRole('link', { name: 'Renewal quote for 50 seats' });

    const [first, second] = rows();
    expect(await within(first!).findByLabelText('Key customer')).toBeInTheDocument();
    expect(within(second!).getByText('Unassigned')).toBeInTheDocument();
    expect(within(second!).getByText('To confirm')).toBeInTheDocument();
    expect(within(second!).getByText('Fabrikam')).toBeInTheDocument();
  });

  it('reads the filters, sort and page from the address', async () => {
    const fetchMock = api();
    renderApp(
      '/threads?group=2&customer=1&category=demo&priority=high&priority=low&status=new' +
        '&review=1&from=2026-11-01&to=2026-11-12&sort=confidence&order=asc&page=2&size=50',
    );

    await screen.findByRole('link', { name: 'Renewal quote for 50 seats' });
    expect(requests(fetchMock)).toEqual([
      {
        group_id: '2',
        customer_id: '1',
        category: 'demo',
        priority: ['high', 'low'],
        status: 'new',
        needs_review: 'true',
        date_from: '2026-11-01',
        date_to: '2026-11-12',
        sort: 'confidence',
        order: 'asc',
        page: '2',
        page_size: '50',
      },
    ]);
    expect(screen.getByText('Lowest confidence first')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Needs review' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByRole('button', { name: /Clear \(8\)/ })).toBeInTheDocument();
  });

  it('narrows to one customer or the unassigned threads, with the other filters', async () => {
    const fetchMock = api();
    const { router } = renderApp('/threads?group=1&page=3');
    await screen.findByRole('link', { name: 'Renewal quote for 50 seats' });
    const customer = screen.getByRole('combobox', { name: 'Customer' });

    await userEvent.click(customer);
    await userEvent.click(await screen.findByTitle('Fabrikam'));

    await waitFor(() => expect(router.state.location.search).toBe('?group=1&customer=2'));
    expect(requests(fetchMock).at(-1)).toEqual({ ...FIRST_PAGE, group_id: '1', customer_id: '2' });

    await userEvent.click(customer);
    await userEvent.click(await screen.findByTitle('Unassigned'));

    await waitFor(() => expect(router.state.location.search).toBe('?group=1&customer=unassigned'));
    expect(requests(fetchMock).at(-1)).toEqual({
      ...FIRST_PAGE,
      group_id: '1',
      unassigned: 'true',
    });

    await userEvent.click(customer);
    await userEvent.click(await screen.findByTitle('All customers'));
    await waitFor(() => expect(router.state.location.search).toBe('?group=1'));
    expect(requests(fetchMock).at(-1)).toEqual({ ...FIRST_PAGE, group_id: '1' });
  });

  it('narrows the list and starts again from the first page', async () => {
    const fetchMock = api();
    const { router } = renderApp('/threads?page=2');
    await screen.findByRole('link', { name: 'Renewal quote for 50 seats' });

    await userEvent.click(screen.getByRole('button', { name: 'Needs review' }));

    await waitFor(() => expect(router.state.location.search).toBe('?review=1'));
    expect(requests(fetchMock).at(-1)).toEqual({ ...FIRST_PAGE, needs_review: 'true' });

    await userEvent.click(screen.getByRole('combobox', { name: 'Group' }));
    await userEvent.click(await screen.findByTitle('Support'));
    await waitFor(() => expect(router.state.location.search).toBe('?group=1&review=1'));

    await userEvent.click(screen.getByRole('button', { name: /Clear \(2\)/ }));
    await waitFor(() => expect(router.state.location.search).toBe(''));
  });

  it('offers only the categories of the active configuration', async () => {
    const fetchMock = api();
    const { router } = renderApp('/threads');
    await screen.findByRole('link', { name: 'Renewal quote for 50 seats' });

    await userEvent.click(screen.getByRole('combobox', { name: 'Category' }));
    const demo = await screen.findByTitle('Demo');
    const items = demo.closest('.rc-virtual-list-holder-inner, .ant-select-dropdown')!;
    expect(
      [...items.querySelectorAll('.ant-select-item-option')].map((item) => item.textContent),
    ).toEqual(['Quote( Extend)', 'Quote( New)', 'Demo', 'Unclassified']);
    expect(screen.queryByTitle('Renewal')).not.toBeInTheDocument();
    expect(screen.queryByTitle('Legacy')).not.toBeInTheDocument();

    await userEvent.click(demo);
    await waitFor(() => expect(router.state.location.search).toBe('?category=demo'));
    expect(requests(fetchMock).at(-1)).toEqual({ ...FIRST_PAGE, category: 'demo' });
  });

  it('sorts by a column, highest priority first', async () => {
    const fetchMock = api();
    const { router } = renderApp('/threads');
    await screen.findByRole('link', { name: 'Renewal quote for 50 seats' });

    await userEvent.click(screen.getByRole('columnheader', { name: /Priority/ }));

    await waitFor(() => expect(router.state.location.search).toBe('?sort=priority&order=desc'));
    expect(requests(fetchMock).at(-1)).toEqual({ ...FIRST_PAGE, sort: 'priority' });
    expect(await screen.findByText('Highest priority first')).toBeInTheDocument();
  });

  it('pages through the list', async () => {
    const fetchMock = api(({ searchParams }) =>
      jsonResponse(threadPage({ total: 45, page: Number(searchParams.get('page')) })),
    );
    const { router } = renderApp('/threads');
    await screen.findByRole('link', { name: 'Renewal quote for 50 seats' });

    await userEvent.click(screen.getByRole('button', { name: 'Page 2' }));

    await waitFor(() => expect(router.state.location.search).toBe('?page=2'));
    expect(requests(fetchMock).at(-1)).toEqual({ ...FIRST_PAGE, page: '2' });
  });

  it('opens a thread from its row and comes back to the same view', async () => {
    api();
    const { router } = renderApp('/threads?priority=high');

    await userEvent.click((await screen.findAllByText('Northwind Traders'))[0]!);

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Renewal quote for 50 seats' }),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/threads/7');

    await userEvent.click(screen.getByRole('link', { name: 'All threads' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/threads'));
    expect(router.state.location.search).toBe('?priority=high');
  });

  it('explains an empty list and offers to clear the filters', async () => {
    api(() => jsonResponse(threadPage({ items: [], total: 0 })));
    const { router } = renderApp('/threads?status=reopened');

    expect(await screen.findByText('No threads match these filters')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));

    await waitFor(() => expect(router.state.location.search).toBe(''));
    expect(await screen.findByText('No customer threads yet')).toBeInTheDocument();
  });

  it('shows a failed load in place and retries', async () => {
    let fail = true;
    api(() =>
      fail
        ? jsonResponse({ error: { code: 'internal_error', details: [] } }, 500)
        : jsonResponse(threadPage()),
    );
    renderApp('/threads');

    expect(
      await screen.findByRole('heading', { name: 'The threads could not be loaded' }),
    ).toBeInTheDocument();
    fail = false;
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));

    expect(
      await screen.findByRole('link', { name: 'Renewal quote for 50 seats' }),
    ).toBeInTheDocument();
  });

  it('uses the same Chinese labels for the category and candidate probabilities', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api(() => {
      const page = threadPage();
      page.items[0]!.category_scores = WIDE_CATEGORY_SCORES;
      return jsonResponse(page);
    }, 'zh-CN');
    renderApp('/threads');

    const [first, second] = await waitFor(() => {
      const found = rows();
      expect(found).toHaveLength(2);
      return found;
    });
    expect(within(first!).getByText('询问 50 个席位的续费报价。')).toBeInTheDocument();
    expect(await within(first!).findAllByText('报价续期')).toHaveLength(2);
    expect(within(first!).getByText('报价新单')).toHaveAttribute('title', '报价新单');
    expect(within(first!).getByText('35%')).toBeInTheDocument();
    expect(within(first!).getByText('高')).toBeInTheDocument();
    expect(within(first!).getByText('3 封邮件')).toBeInTheDocument();
    expect(within(second!).getByText('已回复')).toBeInTheDocument();
    expect(screen.getByText('按最新客户来信排序')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: '主题、发件人或摘要' })).toBeInTheDocument();
  });

  it('limits the list to key customers', async () => {
    const fetchMock = api();
    const { router } = renderApp('/threads');
    await screen.findByRole('link', { name: 'Renewal quote for 50 seats' });

    await userEvent.click(screen.getByRole('button', { name: 'Key customers' }));

    await waitFor(() => expect(router.state.location.search).toBe('?key=1'));
    expect(requests(fetchMock).at(-1)).toEqual({ ...FIRST_PAGE, key_customers: 'true' });
  });

  it('puts a subject, sender or summary search in the address', async () => {
    const fetchMock = api();
    const { router } = renderApp('/threads');
    await screen.findByRole('link', { name: 'Renewal quote for 50 seats' });

    await userEvent.type(
      screen.getByRole('textbox', { name: 'Subject, sender, or summary' }),
      'renewal',
    );

    await waitFor(() => expect(router.state.location.search).toBe('?q=renewal'));
    expect(requests(fetchMock).at(-1)).toEqual({ ...FIRST_PAGE, q: 'renewal' });
  });

  it('waits for a Chinese character before searching', async () => {
    const fetchMock = api();
    const { router } = renderApp('/threads');
    const box = await screen.findByRole('textbox', { name: 'Subject, sender, or summary' });

    fireEvent.compositionStart(box);
    fireEvent.change(box, { target: { value: 'da' } });
    expect(router.state.location.search).toBe('');
    expect(requests(fetchMock).every((query) => query.q === undefined)).toBe(true);

    fireEvent.change(box, { target: { value: '大' } });
    fireEvent.compositionEnd(box);
    await waitFor(() => expect(router.state.location.search).toBe('?q=%E5%A4%A7'));
    expect(requests(fetchMock).at(-1)).toEqual({ ...FIRST_PAGE, q: '大' });
  });
});
