import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import i18n from '@/i18n';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS, overviewFixture } from '@/test/overview';
import { renderApp } from '@/test/renderApp';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'viewer', language: 'en' };

type Route = Parameters<typeof mockFetch>[0][string];

function api(overview: Route = () => jsonResponse(overviewFixture()), language = 'en') {
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, language }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/settings/groups': () => jsonResponse(GROUPS),
    '/api/overview': overview,
  });
}

/** The query of every overview request, in order. */
const requests = (fetchMock: ReturnType<typeof api>) =>
  fetchMock.mock.calls
    .map(([input]) => new URL(String(input), 'http://localhost'))
    .filter((url) => url.pathname === '/api/overview')
    .map((url) => Object.fromEntries(url.searchParams));

const card = (name: string) => screen.getByRole('region', { name });

describe('overview page', () => {
  beforeEach(() => {
    // Only the clock: Thursday 2026-11-12, 12:00 in Shanghai.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-11-12T04:00:00Z'));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('shows the counts of today for every group', async () => {
    const fetchMock = api();
    renderApp('/overview');

    const total = await screen.findByRole('region', { name: 'Customer threads' });
    expect(within(total).getByText('6')).toBeInTheDocument();
    expect(within(total).getByText('+2 vs. previous day')).toBeInTheDocument();
    expect(within(total).getByText('41 in the last 14 days')).toBeInTheDocument();

    const high = card('High priority');
    expect(within(high).getByText('1')).toBeInTheDocument();
    expect(within(high).getByText('17% of threads')).toBeInTheDocument();
    expect(within(card('Medium priority')).getByText('50% of threads')).toBeInTheDocument();
    expect(within(card('Low priority')).getByText('2')).toBeInTheDocument();

    const excluded = card('Excluded mail');
    expect(within(excluded).getByText('5')).toBeInTheDocument();
    expect(within(excluded).getByText('Ads').nextSibling).toHaveTextContent('4');
    expect(within(excluded).getByText('System notifications').nextSibling).toHaveTextContent('1');
    expect(within(excluded).getByRole('link', { name: /View/ })).toHaveAttribute(
      'href',
      '/excluded?from=2026-11-12&to=2026-11-12',
    );

    expect(screen.getByText('Thursday, November 12, 2026')).toBeInTheDocument();
    expect(screen.getByText('Business days in Asia/Shanghai')).toBeInTheDocument();
    expect(requests(fetchMock)).toEqual([{}]);
  });

  it('ranks the categories, busiest first, in their original names', async () => {
    api();
    renderApp('/overview');

    const categories = await screen.findByRole('region', { name: 'By category' });
    expect(
      within(categories).getByText('4 of 13 categories have threads on this day'),
    ).toBeInTheDocument();
    const rows = within(categories).getAllByRole('listitem');
    expect(rows).toHaveLength(13);
    // Ties keep the category order: Inquiry comes before Quote( Extend).
    expect(rows.slice(0, 4).map((row) => row.textContent)).toEqual([
      '01Inquiry233%',
      '02Quote( Extend)233%',
      '03Demo117%',
      '04Unclassified117%',
    ]);
  });

  it('draws 14 days with the selected one last', async () => {
    api();
    renderApp('/overview');

    const days = await screen.findAllByRole('button', { name: /· Threads/ });
    expect(days).toHaveLength(14);
    expect(days[0]).toHaveAccessibleName('Fri, Oct 30 · Threads 3 · Excluded 0');
    expect(days[13]).toHaveAccessibleName('Thu, Nov 12 · Threads 6 · Excluded 5');
    expect(days[13]).toHaveAttribute('aria-current', 'date');
  });

  it('opens a day from the trend', async () => {
    const fetchMock = api(({ searchParams }) =>
      jsonResponse(overviewFixture({ date: searchParams.get('date') ?? '2026-11-12' })),
    );
    const { router } = renderApp('/overview');

    await userEvent.click(await screen.findByRole('button', { name: /^Tue, Nov 3 ·/ }));

    expect(await screen.findByText('Tuesday, November 3, 2026')).toBeInTheDocument();
    expect(router.state.location.search).toBe('?date=2026-11-03');
    expect(requests(fetchMock).at(-1)).toEqual({ date: '2026-11-03' });
  });

  it('hides a series from the trend', async () => {
    api();
    renderApp('/overview');

    const legend = await screen.findByRole('group', { name: 'Series' });
    const high = within(legend).getByRole('button', { name: 'High' });
    expect(high).toHaveAttribute('aria-pressed', 'true');

    await userEvent.click(high);

    expect(high).toHaveAttribute('aria-pressed', 'false');
  });

  it('reads the day and group from the address', async () => {
    const fetchMock = api(() =>
      jsonResponse(overviewFixture({ date: '2026-11-03', group: GROUPS[1]! })),
    );
    renderApp('/overview?date=2026-11-03&group=2');

    expect(await screen.findByText('Tuesday, November 3, 2026')).toBeInTheDocument();
    expect(requests(fetchMock)).toEqual([{ date: '2026-11-03', group_id: '2' }]);
    expect(screen.getAllByText('Sales').length).toBeGreaterThan(0);
  });

  it('ignores a malformed day or group in the address', async () => {
    const fetchMock = api();
    renderApp('/overview?date=2026-02-30&group=abc');

    await screen.findByRole('region', { name: 'Customer threads' });
    expect(requests(fetchMock)).toEqual([{}]);
  });

  it('steps between days but not past today', async () => {
    const fetchMock = api(({ searchParams }) =>
      jsonResponse(overviewFixture({ date: searchParams.get('date') ?? '2026-11-12' })),
    );
    const { router } = renderApp('/overview');
    await screen.findByText('Thursday, November 12, 2026');

    expect(screen.getByRole('button', { name: 'Next day' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Today' })).toBeDisabled();

    await userEvent.click(screen.getByRole('button', { name: 'Previous day' }));
    expect(await screen.findByText('Wednesday, November 11, 2026')).toBeInTheDocument();
    expect(router.state.location.search).toBe('?date=2026-11-11');

    await userEvent.click(screen.getByRole('button', { name: 'Today' }));
    expect(await screen.findByText('Thursday, November 12, 2026')).toBeInTheDocument();
    expect(router.state.location.search).toBe('');
    expect(requests(fetchMock)).toContainEqual({ date: '2026-11-11' });
    expect(requests(fetchMock).at(-1)).toEqual({});
  });

  it('filters by group', async () => {
    const fetchMock = api(({ searchParams }) =>
      jsonResponse(
        overviewFixture({
          group: GROUPS.find((g) => String(g.id) === searchParams.get('group_id')) ?? null,
        }),
      ),
    );
    const { router } = renderApp('/overview');
    await screen.findByRole('region', { name: 'Customer threads' });

    await userEvent.click(screen.getByRole('combobox', { name: 'Group' }));
    await userEvent.click(await screen.findByTitle('Support'));

    await waitFor(() => expect(router.state.location.search).toBe('?group=1'));
    expect(requests(fetchMock).at(-1)).toEqual({ group_id: '1' });
  });

  it('says when nothing came in', async () => {
    api(() =>
      jsonResponse({
        ...overviewFixture({
          counts: {},
          priorities: { high: 0, medium: 0, low: 0 },
          excluded: { marketing: 0, system_notifications: 0 },
        }),
        trend: overviewFixture().trend.map((p) => ({
          ...p,
          total: 0,
          high: 0,
          medium: 0,
          low: 0,
          excluded: 0,
        })),
      }),
    );
    renderApp('/overview');

    expect(await screen.findByText('No mail in these 14 days')).toBeInTheDocument();
    expect(within(card('High priority')).getByText('No threads this day')).toBeInTheDocument();
    expect(within(card('Customer threads')).getByText('Same as previous day')).toBeInTheDocument();
    expect(
      within(card('By category')).getByText('0 of 13 categories have threads on this day'),
    ).toBeInTheDocument();
  });

  it('shows a failed load in place and retries', async () => {
    let fail = true;
    api(() =>
      fail
        ? jsonResponse({ error: { code: 'internal_error', details: [] } }, 500)
        : jsonResponse(overviewFixture()),
    );
    renderApp('/overview');

    expect(
      await screen.findByRole('heading', { name: 'The overview could not be loaded' }),
    ).toBeInTheDocument();
    expect(screen.getByText('The server could not complete the request.')).toBeInTheDocument();

    fail = false;
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('region', { name: 'Customer threads' })).toBeInTheDocument();
  });

  it('offers all groups when the selected one is gone', async () => {
    api(({ searchParams }) =>
      searchParams.has('group_id')
        ? jsonResponse({ error: { code: 'not_found', details: [] } }, 404)
        : jsonResponse(overviewFixture()),
    );
    const { router } = renderApp('/overview?group=9');

    expect(await screen.findByText('The item no longer exists.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Show all groups' }));

    expect(await screen.findByRole('region', { name: 'Customer threads' })).toBeInTheDocument();
    expect(router.state.location.search).toBe('');
  });

  it('is fully translated in Chinese, keeping category names in English', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api(undefined, 'zh-CN');
    renderApp('/overview');

    const total = await screen.findByRole('region', { name: '客户会话' });
    expect(within(total).getByText('较前一天 +2')).toBeInTheDocument();
    expect(within(card('高优先级')).getByText('占会话 17%')).toBeInTheDocument();
    expect(screen.getByText('2026年11月12日 星期四')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '11月12日 周四 · 会话 6 · 已排除 5' })).toBeVisible();
    expect(within(card('按类别')).getByText('Quote( Extend)')).toBeInTheDocument();
    expect(within(card('已排除邮件')).getByText('广告')).toBeInTheDocument();
    // Ant Design spaces out a two-character Chinese label.
    expect(screen.getByRole('button', { name: '今 天' })).toBeDisabled();
  });
});
