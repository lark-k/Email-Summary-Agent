import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import i18n from '@/i18n';
import { annotation, annotationPage } from '@/test/annotations';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS } from '@/test/overview';
import { renderApp } from '@/test/renderApp';
import { QUEUE, reviewItem, reviewPage } from '@/test/review';
import {
  CATEGORIES,
  CLOSE_CATEGORY_SCORES,
  message,
  threadDetail,
  WIDE_CATEGORY_SCORES,
} from '@/test/threads';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'admin', language: 'en' };

type Route = Parameters<typeof mockFetch>[0][string];

const created: Route = (_url, init) =>
  jsonResponse(annotation({ id: 40, ...JSON.parse(String(init.body)) }), 201);

function api({
  queue = () => jsonResponse(reviewPage()),
  detail = () => jsonResponse(threadDetail({ needs_review: true })),
  annotate = created,
  role = 'admin',
  language = 'en',
}: { queue?: Route; detail?: Route; annotate?: Route; role?: string; language?: string } = {}) {
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, role, language }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/settings/groups': () => jsonResponse(GROUPS),
    '/api/categories': () => jsonResponse(CATEGORIES),
    '/api/review': queue,
    '/api/threads/7': detail,
    '/api/threads/7/annotations': (url, init) =>
      init.method === 'POST' ? annotate(url, init) : jsonResponse(annotationPage([])),
  });
}

const queries = (fetchMock: ReturnType<typeof api>) =>
  fetchMock.mock.calls
    .map(([input]) => new URL(String(input), 'http://localhost'))
    .filter((url) => url.pathname === '/api/review')
    .map((url) => Object.fromEntries(url.searchParams));

const row = (text: string) => screen.getByText(text).closest('tr')!;
const backLink = () =>
  screen.getAllByRole('link', { name: 'Review queue' }).find((link) => !link.closest('nav'))!;

describe('review queue page', () => {
  it('shows at most three category probabilities for unclassified and wide-gap results', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api({
      language: 'zh-CN',
      queue: () =>
        jsonResponse(
          reviewPage([
            { ...QUEUE[0]!, confidence: 0.46, category_scores: CLOSE_CATEGORY_SCORES },
            reviewItem({
              confidence: 0.35,
              category_scores: WIDE_CATEGORY_SCORES,
            }),
          ]),
        ),
    });
    renderApp('/review');

    await screen.findByText('Question about invoices');
    expect(row('Question about invoices')).toHaveTextContent('Unclassified');
    const unclassified = within(
      within(row('Question about invoices')).getByRole('group', { name: '类别概率' }),
    );
    expect(await unclassified.findByText('报价新单')).toBeInTheDocument();
    expect(unclassified.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      '报价新单46%',
      '报价续期41%',
      'Demo13%',
    ]);

    const wide = within(
      within(row('Renewal quote for 50 seats')).getByRole('group', { name: '类别概率' }),
    );
    expect(wide.getByText('35%')).toBeInTheDocument();
    expect(wide.getByText('20%')).toBeInTheDocument();
    expect(wide.getAllByRole('listitem')).toHaveLength(3);
    expect(wide.queryByRole('button')).not.toBeInTheDocument();
  });

  it('separates the assigned category and License status from the raw platform ranking', async () => {
    const subject = 'Reset a license on a replacement computer '.repeat(8).trim();
    api({
      queue: () =>
        jsonResponse(
          reviewPage([
            reviewItem({
              subject,
              category: 'reset',
              category_name: 'Tech support(reset)',
              category_scores: WIDE_CATEGORY_SCORES,
              platform: {
                provider: 'f94',
                model: 'platform',
                fit: 0.7,
                automatic: false,
                reasons: [],
                coordinated: true,
                original_code: 'quote_extend',
              },
              license: {
                intent: 'reset',
                status: 'dispatched',
                message_id: 7,
                effective_config_id: 4,
                provider: 'f94',
                model: 'license',
                reviewed: false,
                task_id: 44,
                scores: null,
                pairs: null,
                specialists: null,
                reasons: [],
              },
            }),
          ]),
        ),
    });
    renderApp('/review');

    expect(await screen.findByTitle(subject)).toBeInTheDocument();
    const thread = within(row(subject));
    const category = thread.getByText('Tech support(reset)').closest('td')!;
    expect(within(category).getByTitle('License · License reset · Dispatched')).toBeInTheDocument();
    const scores = thread.getByRole('group', { name: 'Platform probabilities' });
    expect(category).not.toContainElement(scores);
    expect(
      within(scores)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual(['Quote( Extend)35%', 'Quote( New)20%', 'Demo15%']);
  });

  it('targets the selected reason when the same thread also needs a category correction', async () => {
    api({
      queue: () =>
        jsonResponse(reviewPage([reviewItem({ reasons: ['low_confidence', 'license_review'] })])),
    });
    const { router } = renderApp('/review?reason=license_review');
    await userEvent.click(await screen.findByRole('button', { name: 'Review' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/threads/7'));
    await screen.findByRole('heading', { name: 'Renewal quote for 50 seats' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('ranks threads by risk, with their reasons and the count of each reason', async () => {
    const fetchMock = api();
    renderApp('/review');

    expect(
      await screen.findByRole('heading', { name: /2\s*threads to review/ }),
    ).toBeInTheDocument();
    const [first, second] = screen.getAllByRole('row').slice(1);
    expect(first).toHaveTextContent('Question about invoices');
    expect(within(first!).getByText('High')).toBeInTheDocument();
    expect(within(first!).getByText('100%')).toBeInTheDocument();
    const reasons = within(first!).getByRole('list', { name: 'Reasons' });
    expect(
      within(reasons)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual(['Invalid output', 'Unclassified']);
    expect(second).toHaveTextContent('Renewal quote for 50 seats');
    expect(within(second!).getByText('Medium')).toBeInTheDocument();
    expect(within(second!).getByText('Low confidence')).toHaveTextContent('Low confidence30%');

    const tabs = screen.getByRole('radiogroup', { name: 'Reason' });
    expect(tabs).toHaveTextContent(
      'All2Low confidence1Unclassified1Invalid output1Example disagrees0Possible ad0Unknown group3Restricted0',
    );
    expect(queries(fetchMock)).toEqual([{ page: '1', page_size: '20' }]);
  });

  it('filters by reason and group while the counts stay', async () => {
    const fetchMock = api({
      queue: ({ searchParams }) =>
        jsonResponse(
          searchParams.get('reason') === 'unknown_group'
            ? reviewPage([
                reviewItem({
                  id: 12,
                  subject: 'Partner question',
                  reasons: ['unknown_group'],
                  risk: 0.4,
                  groups: [],
                }),
              ])
            : reviewPage(),
        ),
    });
    const { router } = renderApp('/review?page=2');
    await screen.findByText('Question about invoices');

    const tabs = screen.getByRole('radiogroup', { name: 'Reason' });
    await userEvent.click(within(tabs).getByText('Unknown group'));
    await waitFor(() => expect(router.state.location.search).toBe('?reason=unknown_group'));
    const partner = await screen.findByText('Partner question');
    expect(within(partner.closest('tr')!).getByText('Low')).toBeInTheDocument();
    expect(screen.getByText(/Assign its groups to settle them/)).toBeInTheDocument();
    await waitFor(() => expect(tabs).toHaveTextContent('All2'));

    await userEvent.click(screen.getByRole('combobox', { name: 'Group' }));
    await userEvent.click(await screen.findByTitle('Sales'));
    await waitFor(() => expect(router.state.location.search).toBe('?reason=unknown_group&group=2'));
    expect(queries(fetchMock)).toEqual(
      expect.arrayContaining([
        { reason: 'unknown_group', group_id: '2', page: '1', page_size: '20' },
        { group_id: '2', page: '1', page_size: '1' },
      ]),
    );

    await userEvent.click(screen.getByRole('button', { name: /Clear \(2\)/ }));
    await waitFor(() => expect(router.state.location.search).toBe(''));
  });

  it('opens a thread straight into the correction its top reason needs', async () => {
    api();
    const { router } = renderApp('/review?reason=low_confidence');
    await screen.findByText('Renewal quote for 50 seats');

    await userEvent.click(
      within(row('Renewal quote for 50 seats')).getByRole('button', { name: /Annotate/ }),
    );

    const modal = await screen.findByRole('dialog', { name: 'Review category' });
    expect(router.state.location.pathname).toBe('/threads/7');
    await waitFor(() =>
      expect(router.state.location.state).toEqual({ from: '/review?reason=low_confidence' }),
    );

    await userEvent.click(within(modal).getByRole('button', { name: 'Cancel' }));
    await userEvent.click(backLink());
    await waitFor(() => expect(router.state.location.search).toBe('?reason=low_confidence'));
  });

  it('opens possible ads on the marketing field', async () => {
    api({
      queue: () =>
        jsonResponse(reviewPage([reviewItem({ reasons: ['possible_marketing'], risk: 0.5 })])),
    });
    renderApp('/review');
    await screen.findByText('Renewal quote for 50 seats');

    await userEvent.click(screen.getByRole('button', { name: /Annotate/ }));

    expect(await screen.findByRole('dialog', { name: 'Correct Marketing' })).toBeInTheDocument();
  });

  it('opens an unknown group on the customer mail that reached none', async () => {
    api({
      queue: () =>
        jsonResponse(reviewPage([reviewItem({ reasons: ['unknown_group'], risk: 0.4 })])),
      detail: () => jsonResponse(threadDetail({ groups: [], messages: [message({ groups: [] })] })),
    });
    renderApp('/review');
    await screen.findByText('Renewal quote for 50 seats');

    await userEvent.click(screen.getByRole('button', { name: /Annotate/ }));

    const modal = await screen.findByRole('dialog', { name: 'Correct Groups' });
    expect(within(modal).getByText(/Message from Nina Buyer ·/)).toBeInTheDocument();
  });

  it('accepts the displayed category directly from the queue without editing it', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    let submitted: unknown;
    api({
      language: 'zh-CN',
      queue: () => jsonResponse(submitted ? reviewPage([], {}) : reviewPage([QUEUE[1]!])),
      annotate: (url, init) => {
        submitted = JSON.parse(String(init.body));
        return created(url, init);
      },
    });
    const { router } = renderApp('/review?reason=low_confidence');
    await screen.findByText('Renewal quote for 50 seats');
    await userEvent.click(screen.getByRole('button', { name: /标注/ }));
    const modal = await screen.findByRole('dialog', { name: '复核类别' });
    expect(within(modal).getAllByText('报价续期')).toHaveLength(2);
    await userEvent.click(within(modal).getByRole('button', { name: '确认分类正确' }));
    expect(await screen.findByText('已确认分类正确。')).toBeInTheDocument();
    expect(submitted).toEqual({
      stage: 'classification',
      field: 'category',
      value: 'quote_extend',
      action: 'accept',
      expected_updated_at: '2026-11-12T02:31:00Z',
      reason: '',
    });
    await userEvent.click(
      screen.getAllByRole('link', { name: '复核队列' }).find((link) => !link.closest('nav'))!,
    );
    await waitFor(() => expect(router.state.location.search).toBe('?reason=low_confidence'));
    expect(await screen.findByText('这里没有待复核的会话')).toBeInTheDocument();
    expect(screen.queryByText('Renewal quote for 50 seats')).not.toBeInTheDocument();
  });

  it('settles a thread: annotate from the queue, then it leaves the queue', async () => {
    let annotated = false;
    api({
      queue: () => jsonResponse(annotated ? reviewPage([], {}) : reviewPage([QUEUE[1]!])),
      annotate: (url, init) => {
        annotated = true;
        return created(url, init);
      },
    });
    const { router } = renderApp('/review');
    await screen.findByText('Renewal quote for 50 seats');

    await userEvent.click(screen.getByRole('button', { name: /Annotate/ }));
    const modal = await screen.findByRole('dialog', { name: 'Review category' });
    await userEvent.click(within(modal).getByRole('combobox', { name: 'Reviewed category' }));
    await userEvent.click(await screen.findByTitle('Quote( New)'));
    await userEvent.click(within(modal).getByRole('button', { name: 'Save correction' }));
    expect(await screen.findByText('Category was corrected.')).toBeInTheDocument();

    await userEvent.click(backLink());
    await waitFor(() => expect(router.state.location.pathname).toBe('/review'));
    expect(await screen.findByText('Nothing to review')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Browse all threads' })).toHaveAttribute(
      'href',
      '/threads',
    );
  });

  it('denies viewers access to this management page', async () => {
    api({ role: 'viewer' });
    renderApp('/review');
    expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeInTheDocument();
  });

  it('opens a thread from its row', async () => {
    api();
    const { router } = renderApp('/review');
    await screen.findByText('Question about invoices');

    await userEvent.click(within(row('Question about invoices')).getByText('Contoso'));

    await waitFor(() => expect(router.state.location.pathname).toBe('/threads/9'));
    expect(router.state.location.state).toEqual({ from: '/review' });
  });

  it('explains an empty filter and clears it', async () => {
    api({ queue: () => jsonResponse(reviewPage([], {})) });
    const { router } = renderApp('/review?reason=possible_marketing');

    expect(await screen.findByText('No threads to review here')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    await waitFor(() => expect(router.state.location.search).toBe(''));
  });

  it('offers a retry when the queue cannot load', async () => {
    let fail = true;
    api({
      queue: () =>
        fail
          ? jsonResponse({ error: { code: 'internal_error', details: [] } }, 500)
          : jsonResponse(reviewPage()),
    });
    renderApp('/review');

    expect(await screen.findByText('The review queue could not be loaded')).toBeInTheDocument();
    fail = false;
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Question about invoices')).toBeInTheDocument();
  });

  it('is translated in Chinese', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api({ language: 'zh-CN' });
    renderApp('/review');

    expect(await screen.findByRole('heading', { name: /2\s*个会话待复核/ })).toBeInTheDocument();
    expect(within(row('Question about invoices')).getByText('输出不合法')).toBeInTheDocument();
    expect(
      within(row('Question about invoices')).getByRole('button', { name: /标注/ }),
    ).toBeInTheDocument();
  });
});
