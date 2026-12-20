import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import type { ThreadAssignment } from '@/api/customers';
import type { ThreadDetail } from '@/api/threads';
import i18n from '@/i18n';
import { annotationPage } from '@/test/annotations';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { renderApp } from '@/test/renderApp';
import {
  CATEGORIES,
  CLOSE_CATEGORY_SCORES,
  CUSTOMERS,
  message,
  threadDetail,
  WIDE_CATEGORY_SCORES,
} from '@/test/threads';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'viewer', language: 'en' };

type Route = Parameters<typeof mockFetch>[0][string];

function api(thread: Route = () => jsonResponse(threadDetail()), language = 'en') {
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, language }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/categories': () => jsonResponse(CATEGORIES),
    '/api/threads/7': thread,
    '/api/threads/7/annotations': () => jsonResponse(annotationPage([])),
  });
}

const region = (name: string | RegExp) => screen.getByRole('region', { name });
/** The first message from `sender`; the excluded auto-reply comes from the customer too. */
const messageCard = (sender: string) =>
  screen.getAllByRole('article', { name: `Message from ${sender}` })[0]!;

describe('thread detail page', () => {
  it('links a read-only receipt to the separate Agent console only when configured', async () => {
    vi.stubEnv('VITE_LICENSE_AGENT_CONSOLE_URL', 'http://127.0.0.1:18182/');
    try {
      api(() =>
        jsonResponse(
          threadDetail({
            license: {
              intent: 'trial',
              status: 'dispatched',
              message_id: 7,
              effective_config_id: 4,
              model: null,
              provider: null,
              reviewed: false,
              task_id: 44,
              scores: null,
              pairs: null,
              specialists: null,
              reasons: [],
              agent: { ticket: 'LA-ABCDEF123456', state: 'staged' },
            },
          }),
        ),
      );
      renderApp('/threads/7');
      const panel = within(await screen.findByRole('region', { name: 'License routing' }));
      expect(panel.getByText('LA-ABCDEF123456')).toBeInTheDocument();
      expect(panel.getByText('Awaiting approval')).toBeInTheDocument();
      expect(panel.getByRole('link', { name: 'View details' })).toHaveAttribute(
        'href',
        `http://${window.location.hostname}:18182/#LA-ABCDEF123456`,
      );
      expect(panel.queryByRole('button')).not.toBeInTheDocument();
      expect(panel.queryByText('Task #44')).not.toBeInTheDocument();
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it('keeps routing scores separate from the category and hides review actions from viewers', async () => {
    api(() =>
      jsonResponse(
        threadDetail({
          platform: {
            model: 'platform-bundle',
            provider: 'f94',
            fit: 0.8123,
            automatic: true,
            reasons: [],
          },
          license: {
            intent: 'renew',
            status: 'review',
            message_id: 7,
            effective_config_id: 4,
            model: 'license-bundle',
            provider: 'f94',
            reviewed: false,
            task_id: null,
            scores: { reset: -1.02, activation: -1.24, trial: -0.8, renew: 1.7, unclassified: 0.4 },
            pairs: null,
            specialists: null,
            reasons: ['invoice_or_renewal'],
          },
        }),
      ),
    );
    renderApp('/threads/7');
    const routing = await screen.findByRole('region', { name: 'License routing' });
    expect(within(routing).getByText('1.7000')).toBeInTheDocument();
    expect(within(routing).getByText('-1.0200')).toBeInTheDocument();
    expect(within(routing).getByText(/only needs an invoice/)).toBeInTheDocument();
    expect(
      within(routing).getByText('Local logistic regression with specialist checks'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/f94/i)).not.toBeInTheDocument();
    expect(within(routing).queryByRole('button')).not.toBeInTheDocument();
    expect(within(region('Model output')).getByText('0.8123')).toBeInTheDocument();
    expect(within(region('Model output')).getByText('Quote( Extend)')).toBeInTheDocument();
  });
  it('explains a License category without relabeling the platform probabilities', async () => {
    api(() =>
      jsonResponse(
        threadDetail({
          category: 'tech_support_reset',
          category_name: 'Tech support(reset)',
          confidence: null,
          category_scores: WIDE_CATEGORY_SCORES,
          platform: {
            model: 'platform-bundle',
            provider: 'f94',
            fit: 0.92,
            automatic: false,
            reasons: ['insufficient_evidence'],
            coordinated: true,
            original_code: 'quote_extend',
          },
        }),
      ),
    );
    renderApp('/threads/7');
    const model = within(await screen.findByRole('region', { name: 'Model output' }));
    expect(model.getByText('Tech support(reset)')).toBeInTheDocument();
    expect(model.getByText('License requests')).toBeInTheDocument();
    expect(model.queryByText(/still needs review|automatic classification rules/i)).toBeNull();
    expect(screen.queryByText('Needs review')).toBeNull();
    expect(await model.findByText('Quote( Extend)')).toBeInTheDocument();
    const chart = within(screen.getByRole('group', { name: 'Platform probabilities' }));
    expect(chart.getByText('35%')).toBeInTheDocument();
    expect(chart.queryByText('Tech support(reset)')).not.toBeInTheDocument();
  });

  it.each([
    ['invalid_output', 'insufficient_evidence', 'The model output was invalid'],
    ['low_confidence', 'low_match_sample', 'This low-match conversation was sampled for review.'],
  ])('keeps %s visible after License coordination', async (flag, reason, message) => {
    api(() =>
      jsonResponse(
        threadDetail({
          needs_review: true,
          category: 'tech_support_reset',
          category_name: 'Tech support(reset)',
          confidence: null,
          classification: {
            ...threadDetail().classification!,
            confidence: null,
            review_reasons: [flag],
          },
          platform: {
            model: 'platform-bundle',
            provider: 'f94',
            fit: 0.92,
            automatic: false,
            reasons: [reason],
            coordinated: true,
            original_code: 'inquiry',
          },
        }),
      ),
    );
    renderApp('/threads/7');
    const model = within(await screen.findByRole('region', { name: 'Model output' }));
    expect(model.getByText(message)).toBeInTheDocument();
    expect(model.queryByText(/still needs review|automatic classification rules/i)).toBeNull();
  });

  it('shows the model output, configuration and timeline', async () => {
    api();
    renderApp('/threads/7');

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Renewal quote for 50 seats' }),
    ).toBeInTheDocument();

    const summary = region(/^Summary/);
    expect(within(summary).getByText('EN')).toBeInTheDocument();
    expect(within(summary).getByText('Asks for a renewal quote for 50 seats.')).toBeInTheDocument();
    expect(within(summary).getByText('A renewal quote for 50 seats')).toBeInTheDocument();
    expect(within(summary).getByText('Awaiting reply')).toBeInTheDocument();
    expect(within(summary).getByText('Mentions an amount')).toBeInTheDocument();
    expect(within(summary).getByRole('img', { name: 'Confidence 92%' })).toBeInTheDocument();
    expect(within(summary).getByText('Confidence only')).toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Category probabilities' })).not.toBeInTheDocument();

    const model = region('Model output');
    expect(within(model).getByText('Quote( Extend)')).toBeInTheDocument();
    expect(within(model).getByText('Live run')).toBeInTheDocument();
    expect(within(model).getByText('No')).toBeInTheDocument();

    const config = region('Configuration');
    expect(within(config).getByText('3f9a1c0e7b2d…')).toBeInTheDocument();
    expect(within(config).getByText('Snapshot #4')).toBeInTheDocument();

    expect(
      within(region('Reference examples')).getByText(/once example retrieval is turned on/),
    ).toBeInTheDocument();
    expect(within(region('Timeline')).getByText('First message')).toBeInTheDocument();
  });

  it('shows the probabilities in the summary for an unclassified thread', async () => {
    api(() =>
      jsonResponse(
        threadDetail({
          category: 'unclassified',
          category_name: 'Unclassified',
          category_scores: CLOSE_CATEGORY_SCORES,
        }),
      ),
    );
    renderApp('/threads/7');

    const chart = await screen.findByRole('group', { name: 'Category probabilities' });
    expect(region(/^Summary/)).toContainElement(chart);
    expect(await within(chart).findByText('Quote( New)')).toBeInTheDocument();
    expect(within(chart).getByText('46%')).toBeInTheDocument();
    expect(within(chart).getByText('41%')).toBeInTheDocument();
    expect(within(chart).getByText('13%')).toBeInTheDocument();
    expect(within(region('Model output')).getByText('Unclassified')).toBeInTheDocument();
    expect(within(region(/^Summary/)).queryByRole('img')).not.toBeInTheDocument();
  });

  it('shows only the three highest scores even for a high-confidence result', async () => {
    api(() =>
      jsonResponse(
        threadDetail({
          confidence: 0.92,
          category_scores: [
            { code: 'demo', probability: 0.92 },
            { code: 'quote_extend', probability: 0.04 },
            { code: 'quote_new', probability: 0.02 },
            ...WIDE_CATEGORY_SCORES.slice(3).map((score) => ({ ...score, probability: 0.01 })),
          ],
        }),
      ),
    );
    renderApp('/threads/7');

    const chart = within(await screen.findByRole('group', { name: 'Category probabilities' }));
    expect(chart.getByText('92%')).toBeInTheDocument();
    expect(chart.getAllByRole('listitem')).toHaveLength(3);
    expect(chart.queryByRole('button')).not.toBeInTheDocument();
  });

  it('compares the original body with what cleaning kept', async () => {
    api();
    renderApp('/threads/7');

    await screen.findAllByRole('article', { name: 'Message from Nina Buyer' });
    const card = messageCard('Nina Buyer');
    const original = within(card).getByRole('region', { name: 'Original' });
    const cleaned = within(card).getByRole('region', { name: 'Cleaned' });

    expect(within(original).getByText('2 of 4 lines removed')).toBeInTheDocument();
    expect(within(original).getByText('On Mon, Sales wrote:')).toHaveAttribute('data-removed');
    expect(within(original).getByText('Hi team,')).not.toHaveAttribute('data-removed');
    expect(within(cleaned).getByText(/Please send a renewal quote/)).toBeInTheDocument();
    expect(within(cleaned).getByText('Signature, kept apart')).toBeInTheDocument();
    expect(within(card).getByText('seats.xlsx')).toBeInTheDocument();
    expect(within(card).getByText('<renewal-1@northwind.example>')).toBeInTheDocument();

    await userEvent.click(screen.getByText('Cleaned', { selector: '.ant-segmented-item-label' }));

    expect(within(card).queryByRole('region', { name: 'Original' })).not.toBeInTheDocument();
    expect(localStorage.getItem('ui.thread.bodyMode')).toBe('cleaned');
  });

  it('opens customer mail and the latest reply, keeping excluded mail closed', async () => {
    api();
    renderApp('/threads/7');

    await screen.findAllByRole('article', { name: 'Message from Nina Buyer' });
    const auto = screen.getAllByRole('article', { name: 'Message from Nina Buyer' }).at(-1)!;
    expect(within(auto).getByRole('button', { name: /Nina Buyer/ })).toHaveAttribute(
      'aria-expanded',
      'false',
    );

    const reply = messageCard('Ann Sales');
    const toggle = within(reply).getByRole('button', { name: /Ann Sales/ });
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(within(reply).getByText('Internal')).toBeInTheDocument();
    expect(within(reply).getAllByText('We will send it today.')).toHaveLength(2);

    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');

    await userEvent.click(screen.getByRole('button', { name: /Expand all/ }));
    expect(within(auto).getByText('Excluded · System notification')).toBeInTheDocument();
    expect(within(auto).getByText('Out-of-office reply')).toBeInTheDocument();
    expect(within(auto).getByText('Not cleaned yet.')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /Collapse all/ }));
    expect(screen.queryByRole('region', { name: 'Original' })).not.toBeInTheDocument();
  });

  it('marks review reasons, locked fields and corrected bodies', async () => {
    api(() =>
      jsonResponse(
        threadDetail({
          needs_review: true,
          classification: {
            ...threadDetail().classification!,
            confidence: 0.41,
            review_reasons: ['low_confidence'],
            locked_fields: ['category'],
            source: 'annotation_override',
            examples_used: [
              {
                example_id: 12,
                example_set_version_id: 3,
                method: 'fulltext',
                score: 0.82,
                category: 'quote_extend',
                category_name: 'Quote( Extend)',
                subject: 'Renewal for 50 seats',
              },
            ],
          },
          messages: [
            message({ locked_fields: ['cleaned_body'], result_source: 'annotation_override' }),
          ],
        }),
      ),
    );
    renderApp('/threads/7');

    const model = await screen.findByRole('region', { name: 'Model output' });
    expect(within(model).getByText('Low confidence')).toBeInTheDocument();
    expect(within(model).getByText('Annotation')).toBeInTheDocument();
    expect(within(model).getByText('Locked by annotation: Category')).toBeInTheDocument();
    expect(within(model).getByLabelText('Locked')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Confidence 41%' })).toBeInTheDocument();
    expect(within(messageCard('Nina Buyer')).getByText('Corrected')).toBeInTheDocument();

    const examples = region('Reference examples');
    expect(within(examples).getByText('Example #12')).toBeInTheDocument();
    expect(within(examples).getByText('fulltext · Set v3')).toBeInTheDocument();
    expect(within(examples).getByText('Quote( Extend) · Renewal for 50 seats')).toBeInTheDocument();
    expect(within(examples).getByText('0.82')).toBeInTheDocument();
  });

  it('waits for classification and says when the body is past retention', async () => {
    api(() =>
      jsonResponse(
        threadDetail({
          pending: true,
          category: 'unclassified',
          category_name: 'Unclassified',
          confidence: null,
          summary_en: null,
          summary_zh: null,
          classification: null,
          messages: [message({ body_text: null, cleaned_body: null, signature: null })],
        }),
      ),
    );
    renderApp('/threads/7');

    expect(
      await screen.findByText(/The summary appears after the next classification run/),
    ).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'No confidence yet' })).toBeInTheDocument();
    expect(within(region('Configuration')).getByText(/Recorded when/)).toBeInTheDocument();
    expect(screen.getByText(/deleted after the retention period/)).toBeInTheDocument();
    expect(screen.getAllByText('Not classified yet').length).toBeGreaterThan(0);
  });

  it('says when the thread does not exist', async () => {
    api(() => jsonResponse({ error: { code: 'not_found', details: [] } }, 404));
    const { router } = renderApp('/threads/7');

    expect(await screen.findByRole('heading', { name: 'Thread not found' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'All threads' }));
    expect(router.state.location.pathname).toBe('/threads');
  });

  it('treats a malformed id as not found without asking the API', async () => {
    const fetchMock = api();
    renderApp('/threads/abc');

    expect(await screen.findByRole('heading', { name: 'Thread not found' })).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([input]) => String(input).startsWith('/api/threads'))).toBe(
      false,
    );
  });

  it('shows the summary in Chinese, with the original mail untranslated', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api(undefined, 'zh-CN');
    renderApp('/threads/7');

    const summary = await screen.findByRole('region', { name: /^摘要/ });
    expect(within(summary).getByText('中文')).toBeInTheDocument();
    expect(within(summary).getByText('询问 50 个席位的续费报价。')).toBeInTheDocument();
    expect(within(summary).getByText('待回复')).toBeInTheDocument();
    expect(
      screen.getByRole('heading', { level: 1, name: 'Renewal quote for 50 seats' }),
    ).toBeVisible();
    expect(within(region('模型输出')).getByText('实时处理')).toBeInTheDocument();
    expect(screen.getAllByRole('article', { name: '来自 Nina Buyer 的邮件' })).toHaveLength(2);
  });
});

describe('thread customer', () => {
  /** The thread as stored; a manual choice replaces its assignment, as the API does. */
  function customerApi(thread: ThreadDetail, role = 'admin', language = 'en') {
    let current = thread;
    return mockFetch({
      '/api/me': () => jsonResponse({ ...PROFILE, role, language }),
      '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
      '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
      '/api/threads/7': () => jsonResponse(current),
      '/api/threads/7/annotations': () => jsonResponse(annotationPage([])),
      '/api/customers': () => jsonResponse(CUSTOMERS),
      '/api/threads/7/customer': (_url, init) => {
        const { customer_id } = JSON.parse(String(init.body)) as { customer_id: number | null };
        const chosen = CUSTOMERS.find((customer) => customer.id === customer_id);
        const assignment: ThreadAssignment = {
          customer: chosen ? { id: chosen.id, name: chosen.name } : null,
          source: 'manual',
          conflict: false,
          candidates: [],
        };
        current = { ...current, assignment };
        return jsonResponse(assignment);
      },
    });
  }

  const puts = (fetchMock: ReturnType<typeof mockFetch>) =>
    fetchMock.mock.calls
      .filter(
        ([input, init]) => String(input) === '/api/threads/7/customer' && init?.method === 'PUT',
      )
      .map(([, init]) => JSON.parse(String(init?.body)) as unknown);

  const CONFLICT: ThreadAssignment = {
    customer: null,
    source: null,
    conflict: true,
    candidates: [
      { id: 1, name: 'Northwind Traders' },
      { id: 2, name: 'Fabrikam' },
    ],
  };

  it('shows the ruled customer apart from the model suggestion', async () => {
    customerApi(threadDetail());
    renderApp('/threads/7');

    const panel = await screen.findByRole('region', { name: 'Customer' });
    expect(within(panel).getByText('Matched by sender domain')).toBeInTheDocument();
    expect(within(panel).getAllByText('Northwind Traders')).toHaveLength(2);
    expect(await within(panel).findByLabelText('Key customer')).toBeInTheDocument();
    expect(within(panel).getByText('Same as the assigned customer.')).toBeInTheDocument();
    expect(within(panel).queryByRole('button', { name: /^Assign to/ })).not.toBeInTheDocument();
    expect(within(region('Model output')).getByText('Quote( Extend)')).toBeInTheDocument();
  });

  it('waits for an admin to choose when the rules disagree', async () => {
    const fetchMock = customerApi(threadDetail({ assignment: CONFLICT, suggestion: 'fabrikam' }));
    renderApp('/threads/7');

    const panel = await screen.findByRole('region', { name: 'Customer' });
    expect(within(panel).getByText('The rules disagree')).toBeInTheDocument();
    expect(within(panel).getByText('Unassigned')).toBeInTheDocument();
    expect(within(panel).getByText('Waiting for confirmation')).toBeInTheDocument();
    const note = within(panel).getByRole('note');
    expect(within(note).getByRole('button', { name: 'Assign to Fabrikam' })).toBeInTheDocument();
    expect(await within(panel).findByText(/A customer by this name exists/)).toBeInTheDocument();

    await userEvent.click(
      within(note).getByRole('button', { name: 'Assign to Northwind Traders' }),
    );

    expect(
      await screen.findByText('The thread is assigned to Northwind Traders.'),
    ).toBeInTheDocument();
    expect(puts(fetchMock)).toEqual([{ customer_id: 1 }]);
    expect(await within(panel).findByText('Chosen by an admin')).toBeInTheDocument();
    expect(within(panel).queryByRole('note')).not.toBeInTheDocument();
  });

  it('uses a matching suggestion only when an admin assigns it', async () => {
    const fetchMock = customerApi(
      threadDetail({
        assignment: { customer: null, source: null, conflict: false, candidates: [] },
        suggestion: 'Fabrikam',
      }),
    );
    renderApp('/threads/7');

    const panel = await screen.findByRole('region', { name: 'Customer' });
    expect(within(panel).getByText('No rule matches the senders')).toBeInTheDocument();
    expect(puts(fetchMock)).toEqual([]);
    await userEvent.click(await within(panel).findByRole('button', { name: 'Assign to Fabrikam' }));

    expect(await screen.findByText('The thread is assigned to Fabrikam.')).toBeInTheDocument();
    expect(puts(fetchMock)).toEqual([{ customer_id: 2 }]);
  });

  it('offers to add a suggested customer that does not exist yet', async () => {
    customerApi(threadDetail({ suggestion: 'Globex' }));
    renderApp('/threads/7');

    const panel = await screen.findByRole('region', { name: 'Customer' });
    expect(await within(panel).findByText(/No customer has this name yet/)).toBeInTheDocument();
    expect(within(panel).getByRole('link', { name: 'Add Globex as a customer' })).toHaveAttribute(
      'href',
      '/settings?section=customers&add=Globex',
    );
  });

  it('keeps a thread unassigned by hand', async () => {
    const fetchMock = customerApi(threadDetail());
    renderApp('/threads/7');
    const panel = await screen.findByRole('region', { name: 'Customer' });
    const save = within(panel).getByRole('button', { name: 'Assign' });

    await userEvent.click(within(panel).getByRole('combobox', { name: 'Assign by hand' }));
    await userEvent.click(await screen.findByTitle('Leave unassigned'));
    await userEvent.click(save);

    expect(await screen.findByText('The thread stays unassigned.')).toBeInTheDocument();
    expect(puts(fetchMock)).toEqual([{ customer_id: null }]);
    expect(await within(panel).findByText('Left unassigned by an admin')).toBeInTheDocument();
    expect(within(panel).getByRole('button', { name: 'Assign' })).toBeDisabled();
  });

  it('lets viewers see the customer but not change it', async () => {
    customerApi(threadDetail({ assignment: CONFLICT }), 'viewer');
    renderApp('/threads/7');

    const panel = await screen.findByRole('region', { name: 'Customer' });
    expect(within(panel).getByRole('button', { name: 'Assign to Fabrikam' })).toBeDisabled();
    expect(within(panel).queryByRole('combobox')).not.toBeInTheDocument();
  });

  it('is translated in Chinese', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    customerApi(threadDetail({ assignment: CONFLICT }), 'admin', 'zh-CN');
    renderApp('/threads/7');

    const panel = await screen.findByRole('region', { name: '客户' });
    expect(within(panel).getByText('规则冲突')).toBeInTheDocument();
    expect(within(panel).getByText('未归属')).toBeInTheDocument();
    expect(within(panel).getByRole('button', { name: '归给 Fabrikam' })).toBeInTheDocument();
  });
});
