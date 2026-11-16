import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import i18n from '@/i18n';
import { annotationPage } from '@/test/annotations';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { renderApp } from '@/test/renderApp';
import { message, threadDetail } from '@/test/threads';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'viewer', language: 'en' };

type Route = Parameters<typeof mockFetch>[0][string];

function api(thread: Route = () => jsonResponse(threadDetail()), language = 'en') {
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, language }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/threads/7': thread,
    '/api/threads/7/annotations': () => jsonResponse(annotationPage([])),
  });
}

const region = (name: string | RegExp) => screen.getByRole('region', { name });
/** The first message from `sender`; the excluded auto-reply comes from the customer too. */
const messageCard = (sender: string) =>
  screen.getAllByRole('article', { name: `Message from ${sender}` })[0]!;

describe('thread detail page', () => {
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
