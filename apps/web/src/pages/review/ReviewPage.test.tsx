import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import i18n from '@/i18n';
import type { LicenseInfo } from '@/api/threads';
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
const LICENSE: LicenseInfo = {
  intent: 'renew',
  status: 'review',
  message_id: 7,
  task_id: null,
  effective_config_id: 4,
  provider: 'f94',
  model: 'license',
  reviewed: false,
  scores: null,
  pairs: null,
  specialists: null,
  reasons: ['invoice_or_renewal'],
};

type Route = Parameters<typeof mockFetch>[0][string];

const created: Route = (_url, init) =>
  jsonResponse(annotation({ id: 40, ...JSON.parse(String(init.body)) }), 201);

function api({
  queue = () => jsonResponse(reviewPage()),
  detail = () => jsonResponse(threadDetail({ needs_review: true })),
  annotate = created,
  license,
  role = 'admin',
  language = 'en',
}: {
  queue?: Route;
  detail?: Route;
  annotate?: Route;
  license?: Route;
  role?: string;
  language?: string;
} = {}) {
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, role, language }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/settings/groups': () => jsonResponse(GROUPS),
    '/api/categories': () => jsonResponse(CATEGORIES),
    '/api/review': queue,
    '/api/threads/7': detail,
    ...(license && { '/api/threads/7/license': license }),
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
  it.each([
    ['en', 'No risk score available', 'High', 'Low'],
    ['zh-CN', '暂无可用风险评分', '高', '低'],
  ] as const)(
    'distinguishes unscored risk from both endpoints in %s',
    async (language, label, high, low) => {
      await act(() => i18n.changeLanguage(language));
      api({
        language,
        queue: () =>
          jsonResponse(
            reviewPage([
              reviewItem({ id: 8, subject: 'Real zero confidence', confidence: 0, risk: 1 }),
              reviewItem({ id: 9, subject: 'Real zero risk', confidence: 1, risk: 0 }),
              reviewItem({ subject: 'Missing confidence', confidence: null, risk: null }),
            ]),
          ),
      });
      renderApp('/review');
      const dash = await screen.findByRole('img', { name: label });
      const cell = dash.closest('td')!;
      expect(cell.textContent).toBe('—');
      expect(cell.querySelector('[data-level], [style*="width"]')).toBeNull();
      expect(row('Missing confidence')).not.toHaveTextContent('%');
      expect(row('Real zero confidence').cells[0]).toHaveTextContent(`${high}100%`);
      expect(row('Real zero risk').cells[0]).toHaveTextContent(`${low}0%`);
      await userEvent.hover(dash);
      expect(await screen.findByRole('tooltip')).toHaveTextContent(label);
    },
  );

  it.each([
    ['/review', 'Correct Groups'],
    ['/review?reason=low_confidence', 'Review category'],
  ])('uses the first scored reason unless a reason is selected at %s', async (url, title) => {
    api({
      queue: () =>
        jsonResponse(
          reviewPage([
            reviewItem({
              confidence: null,
              risk: 0.4,
              reasons: ['unknown_group', 'low_confidence'],
              groups: [],
            }),
          ]),
        ),
      detail: () =>
        jsonResponse(
          threadDetail({ confidence: null, groups: [], messages: [message({ groups: [] })] }),
        ),
    });
    renderApp(url);
    await userEvent.click(await screen.findByRole('button', { name: /Annotate/ }));
    expect(await screen.findByRole('dialog', { name: title })).toBeInTheDocument();
  });

  it('keeps the category action available without a score', async () => {
    api({
      queue: () => jsonResponse(reviewPage([reviewItem({ confidence: null, risk: null })])),
      detail: () => jsonResponse(threadDetail({ confidence: null, needs_review: true })),
    });
    renderApp('/review');
    await userEvent.click(await screen.findByRole('button', { name: /Annotate/ }));
    expect(await screen.findByRole('dialog', { name: 'Review category' })).toBeInTheDocument();
  });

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
    const fetchMock = api({
      queue: () =>
        jsonResponse(
          reviewPage([
            reviewItem({ license: LICENSE, reasons: ['low_confidence', 'license_review'] }),
          ]),
        ),
      detail: () => jsonResponse(threadDetail({ needs_review: true, license: LICENSE })),
    });
    const { router } = renderApp('/review?reason=license_review');
    await userEvent.click(await screen.findByRole('button', { name: 'Review' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/threads/7'));
    await screen.findByRole('heading', { name: 'Renewal quote for 50 seats' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(queries(fetchMock)).toEqual([{ view: 'license', page: '1', page_size: '20' }]);
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: 'Choose a License action' })).toHaveFocus(),
    );
    await userEvent.click(backLink());
    await waitFor(() => expect(router.state.location.search).toBe('?reason=license_review'));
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
    expect(screen.getByText(/2 for standard review only/)).toBeInTheDocument();
    expect(queries(fetchMock)).toEqual([{ page: '1', page_size: '20' }]);
  });

  it('explains the distinct pending groups in Chinese and updates the counts for another group', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    const fetchMock = api({
      language: 'zh-CN',
      queue: ({ searchParams }) => {
        const scoped = searchParams.get('group_id') === '2';
        const views = scoped
          ? { pending: 5, license: 2, quality: 1 }
          : { pending: 326, license: 107, quality: 84 };
        return jsonResponse({
          ...reviewPage([QUEUE[1]!], {
            low_confidence: scoped ? 4 : 241,
            unclassified: scoped ? 1 : 62,
            license_review: views.license,
          }),
          total: views.pending,
          view_counts: views,
          license_with_other_review: scoped ? 1 : 22,
        });
      },
    });
    renderApp('/review');
    expect(
      await screen.findByText(
        '共 326 个待处理会话，其中仅需分类复核 219 个，仅需 License 核实 85 个，两项均需处理 22 个。',
      ),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole('combobox', { name: 'Group' }));
    await userEvent.click(await screen.findByTitle('Sales'));
    expect(
      await screen.findByText(
        '共 5 个待处理会话，其中仅需分类复核 3 个，仅需 License 核实 1 个，两项均需处理 1 个。',
      ),
    ).toBeInTheDocument();
    expect(queries(fetchMock)).toHaveLength(2);
  });

  it('keeps scope and page size, resets paging and never shows another view while loading', async () => {
    const views = { pending: 326, license: 107, quality: 84 };
    let release!: (value: Response) => void;
    const licensePage = new Promise<Response>((resolve) => {
      release = resolve;
    });
    const fetchMock = api({
      queue: ({ searchParams }) => {
        if (searchParams.get('view') === 'license') return licensePage;
        if (searchParams.get('view') === 'quality') {
          return jsonResponse({
            ...reviewPage([reviewItem({ subject: 'Sample only', reasons: ['low_match_sample'] })], {
              low_match_sample: 84,
            }),
            view_counts: views,
            total: 84,
          });
        }
        return jsonResponse({
          ...reviewPage(QUEUE, { low_confidence: 241, unclassified: 62, license_review: 107 }),
          total: 241,
          view_counts: views,
          license_with_other_review: 22,
        });
      },
    });
    const { router } = renderApp('/review?reason=low_confidence&group=2&page=3&size=10');
    await screen.findByText('Question about invoices');
    const switcher = within(screen.getByRole('radiogroup', { name: 'Review view' }));
    expect(switcher.getByText('Pending')).toHaveTextContent('Pending326');
    expect(switcher.getByText('License review')).toHaveTextContent('License review107');
    expect(switcher.getByText('Quality sampling')).toHaveTextContent('Quality sampling84');
    expect(screen.getByText(/Before filtering by reason/)).toHaveTextContent(
      '326 pending in total · 219 for category review only · 85 for License verification only · 22 for both checks',
    );
    const reasons = within(screen.getByRole('radiogroup', { name: 'Reason' }));
    expect(reasons.queryByText('License review')).toBeNull();
    expect(reasons.getByText('All')).toHaveTextContent('All326');
    await userEvent.click(switcher.getByText('License review'));
    await waitFor(() =>
      expect(router.state.location.search).toBe(
        '?view=license&reason=low_confidence&group=2&size=10',
      ),
    );
    expect(screen.queryByText('Question about invoices')).toBeNull();
    expect(screen.queryByText(/219 for category review only/)).toBeNull();
    release(
      jsonResponse({
        ...reviewPage(
          [reviewItem({ subject: 'Mixed request', reasons: ['low_confidence', 'license_review'] })],
          { low_confidence: 22, license_review: 107 },
        ),
        view_counts: views,
        license_with_other_review: 22,
        total: 22,
      }),
    );
    const mixed = await screen.findByText('Mixed request');
    expect(
      within(mixed.closest('tr')!).getByRole('button', { name: 'Review' }),
    ).toBeInTheDocument();
    expect(reasons.getByText('All')).toHaveTextContent('All107');
    expect(reasons.getByText('Low confidence')).toHaveTextContent('Low confidence22');
    expect(screen.getByText(/Before filtering by reason/)).toHaveTextContent(
      '107 awaiting License verification · 85 for verification only · 22 for verification and category review',
    );
    await userEvent.click(switcher.getByText('Quality sampling'));
    expect(await screen.findByText('Sample only')).toBeInTheDocument();
    expect(
      screen.getByText('Distinct threads (410) · 326 pending · 84 for quality sampling only'),
    ).toBeInTheDocument();
    expect(router.state.location.search).toBe('?view=quality&group=2&size=10');
    expect(screen.queryByRole('radiogroup', { name: 'Reason' })).toBeNull();
    expect(queries(fetchMock).at(-1)).toEqual({
      view: 'quality',
      group_id: '2',
      page: '1',
      page_size: '10',
    });
    await userEvent.click(screen.getByRole('button', { name: /Clear \(1\)/ }));
    await waitFor(() => expect(router.state.location.search).toBe('?view=quality&size=10'));
    await userEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(queries(fetchMock).length).toBe(5));
    expect(fetchMock.mock.calls.every(([, init]) => init?.method === 'GET')).toBe(true);
  });

  it('confirms the original sampled category and returns to the last valid page', async () => {
    let confirmed = false;
    const category = { category: 'unclassified', category_name: 'Unclassified' };
    const sample = reviewItem({ ...category, needs_review: false, reasons: ['low_match_sample'] });
    const fetchMock = api({
      queue: ({ searchParams }) => {
        const last = searchParams.get('page') === '2';
        const items = last
          ? confirmed
            ? []
            : [sample]
          : [reviewItem({ id: 10, subject: 'Previous page', reasons: ['low_match_sample'] })];
        const total = confirmed ? 10 : 11;
        return jsonResponse({
          ...reviewPage(items, { low_match_sample: total }),
          page: last ? 2 : 1,
          total,
          view_counts: { pending: 5, license: 1, quality: total },
        });
      },
      detail: () => jsonResponse(threadDetail({ ...category, quality_sample: !confirmed })),
      annotate: (url, init) => {
        expect(JSON.parse(String(init.body))).toMatchObject({
          field: 'category',
          value: 'unclassified',
          action: 'accept',
        });
        confirmed = true;
        return created(url, init);
      },
    });
    const { router } = renderApp('/review?view=quality&group=2&page=2&size=10');
    expect(await screen.findByText('Very low business fit sample')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Annotate/ }));
    const modal = await screen.findByRole('dialog', { name: 'Review category' });
    expect(backLink()).toHaveAttribute('href', '/review?view=quality&group=2&page=2&size=10');
    expect(screen.getByText('Quality sampling')).toBeInTheDocument();
    await userEvent.click(within(modal).getByRole('button', { name: 'Confirm category' }));
    await waitFor(() => expect(screen.queryByText('Quality sampling')).toBeNull());
    await userEvent.click(backLink());
    expect(await screen.findByText('Previous page')).toBeInTheDocument();
    expect(router.state.location.search).toBe('?view=quality&group=2&size=10');
    expect(queries(fetchMock).at(-1)).toEqual({
      view: 'quality',
      group_id: '2',
      page: '1',
      page_size: '10',
    });
    expect(screen.getByText('Quality sampling')).toHaveTextContent('Quality sampling10');
  });

  it('moves a mixed thread to quality after License verification, retaining the current view', async () => {
    let reviewed = false;
    const detail = () =>
      threadDetail({
        quality_sample: true,
        needs_review: !reviewed,
        license: reviewed
          ? { ...LICENSE, status: 'not_dispatched', reviewed: true, reasons: [] }
          : LICENSE,
      });
    api({
      queue: () =>
        jsonResponse({
          ...reviewPage(
            reviewed
              ? []
              : [reviewItem({ license: LICENSE, reasons: ['license_review', 'low_match_sample'] })],
            {},
          ),
          view_counts: reviewed
            ? { pending: 0, license: 0, quality: 1 }
            : { pending: 1, license: 1, quality: 0 },
        }),
      detail: () => jsonResponse(detail()),
      license: (_url, init) => {
        expect(JSON.parse(String(init.body))).toEqual({ message_id: 7, intent: 'unclassified' });
        reviewed = true;
        return jsonResponse(detail());
      },
    });
    const { router } = renderApp('/review?view=license');
    await userEvent.click(await screen.findByRole('button', { name: 'Review' }));
    await userEvent.click(await screen.findByRole('combobox', { name: 'Choose a License action' }));
    await userEvent.click(await screen.findByTitle('Do not dispatch'));
    await userEvent.click(screen.getByRole('button', { name: 'Review' }));
    await userEvent.click(await screen.findByRole('button', { name: 'OK' }));
    expect(await screen.findByText('Quality sampling')).toBeInTheDocument();
    expect(screen.queryByText('Needs review')).toBeNull();
    await userEvent.click(backLink());
    expect(await screen.findByText('No License requests to verify')).toBeInTheDocument();
    expect(screen.getByText(/0 awaiting License verification/)).toBeInTheDocument();
    expect(router.state.location.search).toBe('?view=license');
    expect(screen.getByText('Quality sampling')).toHaveTextContent('Quality sampling1');
    expect(screen.getByText('Pending')).toHaveTextContent('Pending0');
  });

  it('filters by reason and group while the counts stay', async () => {
    const fetchMock = api({
      queue: ({ searchParams }) =>
        jsonResponse(
          searchParams.get('reason') === 'unknown_group'
            ? {
                ...reviewPage([
                  reviewItem({
                    id: 12,
                    subject: 'Partner question',
                    reasons: ['unknown_group'],
                    risk: 0.4,
                    groups: [],
                  }),
                ]),
                view_counts: { pending: 2, license: 0, quality: 0 },
              }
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
    expect(queries(fetchMock)).toContainEqual({
      reason: 'unknown_group',
      group_id: '2',
      page: '1',
      page_size: '20',
    });
    expect(queries(fetchMock).some((query) => query.page_size === '1')).toBe(false);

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

  it('clears an empty group without leaving the quality view', async () => {
    api({ queue: () => jsonResponse(reviewPage([], {})) });
    const { router } = renderApp('/review?view=quality&group=3&size=50');
    await userEvent.click(await screen.findByRole('button', { name: 'Clear filters' }));
    expect(await screen.findByText('No quality samples to check')).toBeInTheDocument();
    expect(router.state.location.search).toBe('?view=quality&size=50');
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
    const views = screen.getByRole('radiogroup', { name: '复核视角' });
    expect(views).toHaveTextContent('待处理2License 待核实0质量抽查0');
    expect(within(row('Question about invoices')).getByText('输出不合法')).toBeInTheDocument();
    expect(
      within(row('Question about invoices')).getByRole('button', { name: /标注/ }),
    ).toBeInTheDocument();
  });

  it.each([
    ['zh-CN', '极低业务匹配度抽查', '标注', '复核视角', '质量抽查'],
    ['en', 'Very low business fit sample', 'Annotate', 'Review view', 'Quality sampling'],
  ])(
    'keeps the complete sample and its action on a narrow %s queue',
    async (language, reason, action, label, view) => {
      vi.stubGlobal(
        'ResizeObserver',
        class {
          readonly callback: ResizeObserverCallback;
          constructor(callback: ResizeObserverCallback) {
            this.callback = callback;
          }
          observe(target: Element) {
            if (target.parentElement?.getAttribute('aria-labelledby') === 'review-heading') {
              this.callback([{ target, contentRect: { width: 340 } } as ResizeObserverEntry], this);
            }
          }
          unobserve() {}
          disconnect() {}
        },
      );
      await act(() => i18n.changeLanguage(language));
      const subject = 'A long title for a sampled message '.repeat(8).trim();
      api({
        language,
        queue: () =>
          jsonResponse({
            ...reviewPage([
              reviewItem({
                subject,
                category: 'unclassified',
                category_name: 'Unclassified',
                category_scores: WIDE_CATEGORY_SCORES,
                reasons: ['low_match_sample'],
              }),
            ]),
            view_counts: { pending: 0, license: 0, quality: 1 },
          }),
      });
      renderApp('/review?view=quality');
      const item = within((await screen.findByTitle(subject)).closest('tr')!);
      expect(screen.queryByRole('columnheader')).toBeNull();
      expect(
        within(screen.getByRole('radiogroup', { name: label })).getByText(view),
      ).toHaveTextContent('1');
      expect(item.getByText(reason)).toBeInTheDocument();
      expect(item.getByText('Unclassified')).toBeInTheDocument();
      expect(within(item.getByRole('group')).getAllByRole('listitem')).toHaveLength(3);
      expect(item.getByRole('button', { name: new RegExp(action) })).toBeEnabled();
    },
  );
});
