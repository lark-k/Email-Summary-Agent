import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { AnnotationItem } from '@/api/annotations';
import i18n from '@/i18n';
import { annotation, annotationPage, confirmation } from '@/test/annotations';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS } from '@/test/overview';
import { renderApp } from '@/test/renderApp';
import { CATEGORIES, threadDetail } from '@/test/threads';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'admin', language: 'en' };

type Route = Parameters<typeof mockFetch>[0][string];

const body = (init: RequestInit) => JSON.parse(String(init.body)) as Record<string, unknown>;
const refused = (status: number, code: string, details: unknown[] = []) =>
  jsonResponse({ error: { code, details } }, status);

function api({
  role = 'admin',
  language = 'en',
  annotations = [],
  routes = {},
}: {
  role?: string;
  language?: string;
  annotations?: AnnotationItem[];
  routes?: Record<string, Route>;
} = {}) {
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, role, language }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/threads/7': () => jsonResponse(threadDetail()),
    '/api/threads/7/annotations': (_url, init) =>
      init.method === 'POST'
        ? jsonResponse(annotation({ id: 40, ...body(init) }), 201)
        : jsonResponse(annotationPage(annotations)),
    '/api/categories': () => jsonResponse(CATEGORIES),
    '/api/settings/groups': () => jsonResponse(GROUPS),
    ...routes,
  });
}

/** The bodies sent to `path` with `method`; a request without a body reads as undefined. */
const calls = (fetchMock: ReturnType<typeof api>, path: string, method: string) =>
  fetchMock.mock.calls
    .filter(([input]) => new URL(String(input), 'http://localhost').pathname === path)
    .filter(([, init]) => init?.method === method)
    .map(([, init]) => (init?.body ? JSON.parse(String(init.body)) : undefined));

const panel = () => screen.getByRole('region', { name: 'Annotations' });
const dialog = async () => (await screen.findAllByRole('dialog')).at(-1)!;
const popover = () => screen.getAllByRole('tooltip').at(-1)!;

describe('thread annotations', () => {
  it('corrects a thread field with a reason', async () => {
    const fetchMock = api();
    renderApp('/threads/7');

    await userEvent.click(await screen.findByRole('button', { name: 'Correct Category' }));
    const modal = await screen.findByRole('dialog', { name: 'Review category' });
    expect(within(modal).getByText(/locks the current category/)).toBeInTheDocument();
    expect(within(modal).getByRole('button', { name: 'Confirm category' })).toBeEnabled();

    await userEvent.click(within(modal).getByRole('combobox', { name: 'Reviewed category' }));
    await userEvent.click(await screen.findByTitle('Quote( New)'));
    expect(within(modal).getByText(/locks the field/)).toBeInTheDocument();
    const save = within(modal).getByRole('button', { name: 'Save correction' });
    await userEvent.type(
      within(modal).getByRole('textbox', { name: 'Reason (optional)' }),
      '  More seats for a new team  ',
    );
    await userEvent.click(save);

    expect(await screen.findByText('Category was corrected.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/threads/7/annotations', 'POST')).toEqual([
      {
        stage: 'classification',
        field: 'category',
        value: 'quote_new',
        action: 'correct',
        expected_updated_at: '2026-11-12T02:31:00Z',
        reason: 'More seats for a new team',
      },
    ]);
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Review category' })).not.toBeInTheDocument(),
    );
  });

  it('switches back to accepting the original choice and surfaces a stale review', async () => {
    const fetchMock = api({
      routes: {
        '/api/threads/7/annotations': (_url, init) =>
          init.method === 'POST'
            ? refused(409, 'conflict', [{ code: 'category_review_stale' }])
            : jsonResponse(annotationPage([])),
      },
    });
    renderApp('/threads/7');
    await userEvent.click(await screen.findByRole('button', { name: 'Correct Category' }));
    const modal = await dialog();
    const selector = within(modal).getByRole('combobox', { name: 'Reviewed category' });
    await userEvent.click(selector);
    await userEvent.click(await screen.findByTitle('Quote( New)'));
    expect(within(modal).getByRole('button', { name: 'Save correction' })).toBeEnabled();
    await userEvent.click(selector);
    await userEvent.click(await screen.findByTitle('Quote( Extend)'));
    await userEvent.click(within(modal).getByRole('button', { name: 'Confirm category' }));
    expect(await within(modal).findByText(/The classification changed/)).toBeInTheDocument();
    expect(calls(fetchMock, '/api/threads/7/annotations', 'POST')).toEqual([
      expect.objectContaining({ value: 'quote_extend', action: 'accept' }),
    ]);
  });

  it('does not offer to confirm a pending placeholder', async () => {
    api({
      routes: {
        '/api/threads/7': () =>
          jsonResponse(
            threadDetail({ category: 'unclassified', pending: true, classification: null }),
          ),
      },
    });
    renderApp('/threads/7');
    await userEvent.click(await screen.findByRole('button', { name: 'Correct Category' }));
    const modal = await dialog();
    expect(within(modal).getByRole('button', { name: 'Save correction' })).toBeDisabled();
    expect(within(modal).queryByRole('button', { name: 'Confirm category' })).toBeNull();
    await userEvent.click(within(modal).getByRole('combobox'));
    await userEvent.click(await screen.findByTitle('Quote( New)'));
    expect(within(modal).getByRole('button', { name: 'Save correction' })).toBeEnabled();
  });

  it('shows a confirmed category once and keeps the sample purpose separate', async () => {
    api({ annotations: [annotation({ action: 'accept', new_value: 'quote_extend' })] });
    renderApp('/threads/7');
    const item = await screen.findByRole('article', { name: 'Annotation of Category' });
    expect(within(item).getByText('Category confirmed · Quote( Extend)')).toBeInTheDocument();
    expect(within(item).getByText('Awaiting purpose')).toBeInTheDocument();
    expect(within(item).queryByText(/Before:/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Correct Category' }));
    const modal = await dialog();
    expect(within(modal).getByRole('button', { name: 'Save correction' })).toBeDisabled();
    expect(within(modal).queryByRole('button', { name: 'Confirm category' })).toBeNull();
  });

  it('corrects a field of one message', async () => {
    const fetchMock = api();
    renderApp('/threads/7');

    const card = (await screen.findAllByRole('article', { name: 'Message from Nina Buyer' }))[0]!;
    await userEvent.click(
      within(card).getByRole('button', { name: 'Correct Message from Nina Buyer' }),
    );
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Exclusion' }));

    const modal = await dialog();
    expect(within(modal).getByText(/Message from Nina Buyer ·/)).toBeInTheDocument();
    expect(within(modal).getAllByText('Not excluded').length).toBeGreaterThan(0);
    await userEvent.click(within(modal).getByText('Ad'));
    await userEvent.click(within(modal).getByRole('button', { name: 'Save correction' }));

    await screen.findByText('Exclusion was corrected.');
    expect(calls(fetchMock, '/api/threads/7/annotations', 'POST')).toEqual([
      { stage: 'filtering', field: 'exclusion', value: 'marketing', message_id: 71, reason: '' },
    ]);
  });

  it('stores a cleared ask as none', async () => {
    const fetchMock = api();
    renderApp('/threads/7');

    await userEvent.click(await screen.findByRole('button', { name: 'Correct Summary' }));
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Ask' }));
    const modal = await dialog();
    await userEvent.clear(within(modal).getByRole('textbox', { name: 'Corrected value' }));
    await userEvent.click(within(modal).getByRole('button', { name: 'Save correction' }));

    await screen.findByText('Ask was corrected.');
    expect(calls(fetchMock, '/api/threads/7/annotations', 'POST')).toEqual([
      { stage: 'summary', field: 'ask', value: null, reason: '' },
    ]);
  });

  it('shows a refused reason under its field', async () => {
    api({
      routes: {
        '/api/threads/7/annotations': (_url, init) =>
          init.method === 'POST'
            ? refused(422, 'validation_failed', [{ field: 'body.reason', code: 'string_too_long' }])
            : jsonResponse(annotationPage([])),
      },
    });
    renderApp('/threads/7');

    await userEvent.click(await screen.findByRole('button', { name: 'Correct Needs reply' }));
    const modal = await dialog();
    await userEvent.click(within(modal).getByText('No'));
    await userEvent.click(within(modal).getByRole('button', { name: 'Save correction' }));

    expect(await within(modal).findByText('The value is too long.')).toBeInTheDocument();
    expect(screen.getByRole('dialog', { name: 'Correct Needs reply' })).toBeInTheDocument();
  });

  it('warns when a correction replaces an annotation and resets confirmations', async () => {
    api({
      annotations: [annotation({ confirmation_status: 'confirmed', purpose: 'train' })],
    });
    renderApp('/threads/7');
    await within(await screen.findByRole('region', { name: 'Annotations' })).findByText(
      'Used for training',
      { selector: 'article *' },
    );

    await userEvent.click(screen.getByRole('button', { name: 'Correct Category' }));
    const modal = await dialog();
    expect(within(modal).getByText(/replaces your previous annotation/)).toBeInTheDocument();
    expect(
      within(modal).getByText(
        "The thread's confirmed annotation goes back to awaiting confirmation.",
      ),
    ).toBeInTheDocument();
  });

  it('lists what is in effect, with the replaced and revoked history on demand', async () => {
    api({
      annotations: [
        annotation(),
        annotation({
          id: 30,
          field: 'priority',
          stage: 'priority',
          old_value: 'medium',
          new_value: 'low',
          reason: '',
          created_by_id: 2,
          status: 'revoked',
          revoked_by_id: 2,
          revoked_at: '2026-11-12T04:30:00Z',
        }),
      ],
    });
    renderApp('/threads/7');

    const item = await within(
      await screen.findByRole('region', { name: 'Annotations' }),
    ).findByRole('article', { name: 'Annotation of Category' });
    expect(within(item).getByText('In effect')).toBeInTheDocument();
    expect(within(item).getByText('Awaiting confirmation')).toBeInTheDocument();
    expect(await within(item).findByText('Quote( Extend)')).toBeInTheDocument();
    expect(within(item).getByText('Quote( New)')).toBeInTheDocument();
    expect(within(item).getByText(/not a renewal/)).toBeInTheDocument();
    expect(within(item).getByText(/^By you ·/)).toBeInTheDocument();
    expect(
      within(panel()).queryByRole('article', { name: 'Annotation of Priority' }),
    ).not.toBeInTheDocument();

    await userEvent.click(within(panel()).getByText('All (2)'));

    const revoked = within(panel()).getByRole('article', { name: 'Annotation of Priority' });
    expect(within(revoked).getByText('Revoked')).toBeInTheDocument();
    expect(within(revoked).getByText(/By admin #2 ·.*revoked by admin #2/)).toBeInTheDocument();
    expect(within(revoked).queryByRole('button', { name: 'Revoke' })).not.toBeInTheDocument();
  });

  it('confirms pending annotations and lets the purpose be decided', async () => {
    const fetchMock = api({
      annotations: [
        annotation(),
        annotation({
          id: 32,
          field: 'summary_en',
          stage: 'summary',
          old_value: 'Asks for a renewal quote for 50 seats.',
          new_value: 'Asks for a quote for 50 new seats.',
        }),
      ],
      routes: {
        '/api/annotations/confirm-batch': () =>
          jsonResponse([confirmation(), confirmation({ id: 52, annotation_id: 32 })]),
      },
    });
    renderApp('/threads/7');

    await userEvent.click(await screen.findByRole('button', { name: /Confirm \(2\)/ }));
    const modal = await dialog();
    expect(within(modal).getAllByRole('checkbox', { checked: true })).toHaveLength(2);
    expect(within(modal).getByRole('radio', { name: /Decide automatically/ })).toBeChecked();
    await userEvent.click(within(modal).getByRole('button', { name: /Confirm 2 annotations/ }));

    expect(
      await screen.findByText('2 annotations were confirmed for training.'),
    ).toBeInTheDocument();
    expect(calls(fetchMock, '/api/annotations/confirm-batch', 'POST')).toEqual([
      { annotation_ids: [31, 32] },
    ]);
  });

  it('confirms the chosen annotations for a chosen purpose', async () => {
    const fetchMock = api({
      annotations: [annotation(), annotation({ id: 32, field: 'ask', stage: 'summary' })],
      routes: {
        '/api/annotations/31/confirm': () => jsonResponse(confirmation({ purpose: 'eval' }), 201),
      },
    });
    renderApp('/threads/7');

    await userEvent.click(await screen.findByRole('button', { name: /Confirm \(2\)/ }));
    const modal = await dialog();
    await userEvent.click(within(modal).getByRole('checkbox', { name: /^Ask/ }));
    await userEvent.click(within(modal).getByRole('radio', { name: /^Evaluation/ }));
    await userEvent.click(within(modal).getByRole('button', { name: /Confirm 1 annotation/ }));

    expect(
      await screen.findByText('1 annotation was confirmed for evaluation.'),
    ).toBeInTheDocument();
    expect(calls(fetchMock, '/api/annotations/31/confirm', 'POST')).toEqual([{ purpose: 'eval' }]);
    expect(calls(fetchMock, '/api/annotations/32/confirm', 'POST')).toEqual([]);
  });

  it("joins the thread's purpose once it has one", async () => {
    const fetchMock = api({
      annotations: [
        annotation({ confirmation_status: 'confirmed', purpose: 'eval' }),
        annotation({ id: 32, field: 'ask', stage: 'summary' }),
      ],
      routes: {
        '/api/annotations/32/confirm': () =>
          jsonResponse(confirmation({ annotation_id: 32, purpose: 'eval' }), 201),
      },
    });
    renderApp('/threads/7');

    await userEvent.click(await screen.findByRole('button', { name: /Confirm \(1\)/ }));
    const modal = await dialog();
    expect(within(modal).getByText(/keep its original purpose/)).toBeInTheDocument();
    expect(within(modal).queryByRole('radio')).not.toBeInTheDocument();
    await userEvent.click(within(modal).getByRole('button', { name: /Confirm 1 annotation/ }));

    await screen.findByText('1 annotation was confirmed for evaluation.');
    expect(calls(fetchMock, '/api/annotations/32/confirm', 'POST')).toEqual([{ purpose: 'eval' }]);
  });

  it('remembers the group after withdrawal without claiming it is in use', async () => {
    const fetchMock = api({
      annotations: [annotation({ thread_purpose: 'eval' })],
      routes: {
        '/api/annotations/31/confirm': () => jsonResponse(confirmation({ purpose: 'eval' })),
      },
    });
    renderApp('/threads/7');
    const open = await screen.findByRole('button', { name: /Confirm \(1\)/ });
    expect(screen.queryByText('Used for evaluation')).not.toBeInTheDocument();
    await userEvent.click(open);
    const modal = await dialog();
    expect(within(modal).queryByRole('radio')).not.toBeInTheDocument();
    expect(within(modal).getByText('Used for evaluation')).toBeInTheDocument();
    await userEvent.click(within(modal).getByRole('button', { name: /Confirm 1 annotation/ }));
    await screen.findByText('1 annotation was confirmed for evaluation.');
    expect(calls(fetchMock, '/api/annotations/31/confirm', 'POST')).toEqual([{ purpose: 'eval' }]);
  });

  it('explains a duplicate that serves the other purpose', async () => {
    api({
      annotations: [annotation()],
      routes: {
        '/api/annotations/31/confirm': () =>
          refused(409, 'conflict', [
            {
              code: 'cross_purpose_duplicate',
              match: 'near_duplicate',
              annotation_id: 9,
              purpose: 'eval',
            },
          ]),
      },
    });
    renderApp('/threads/7');

    await userEvent.click(await screen.findByRole('button', { name: /Confirm \(1\)/ }));
    const modal = await dialog();
    await userEvent.click(within(modal).getByRole('button', { name: /Confirm 1 annotation/ }));

    expect(await screen.findByText('Not confirmed')).toBeInTheDocument();
    expect(
      screen.getByText(
        /nearly identical to a message assigned to evaluation\. Select evaluation or use the automatic split/,
      ),
    ).toBeInTheDocument();
    expect(within(modal).getByRole('button', { name: /Confirm 1 annotation/ })).toBeEnabled();
  });

  it('keeps the evaluation assignment fixed', async () => {
    api({ annotations: [annotation({ confirmation_status: 'confirmed', purpose: 'eval' })] });
    renderApp('/threads/7');
    expect((await screen.findAllByText('Used for evaluation')).length).toBeGreaterThan(0);
    expect(screen.queryByRole('button', { name: 'Change purpose' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Withdraw confirmation' })).toBeEnabled();
  });

  it('withdraws a confirmation and revokes an annotation', async () => {
    const fetchMock = api({
      annotations: [annotation({ confirmation_status: 'confirmed', purpose: 'train' })],
      routes: {
        '/api/annotations/31/unconfirm': () => jsonResponse(confirmation({ active: false })),
        '/api/annotations/31/revoke': () => jsonResponse(annotation({ status: 'revoked' })),
      },
    });
    renderApp('/threads/7');

    const item = await within(
      await screen.findByRole('region', { name: 'Annotations' }),
    ).findByRole('article', { name: 'Annotation of Category' });
    await userEvent.click(within(item).getByRole('button', { name: 'Withdraw confirmation' }));
    expect(
      within(popover()).getByText(/use for training stops until you confirm it again/),
    ).toBeInTheDocument();
    await userEvent.click(within(popover()).getByRole('button', { name: 'Withdraw' }));
    await screen.findByText('The confirmation was withdrawn.');
    expect(calls(fetchMock, '/api/annotations/31/unconfirm', 'POST')).toEqual([undefined]);

    await userEvent.click(within(item).getByRole('button', { name: 'Revoke' }));
    expect(
      within(popover()).getByText(/field unlocks\. The thread's confirmed annotation goes back/),
    ).toBeInTheDocument();
    await userEvent.click(within(popover()).getByRole('button', { name: 'Revoke' }));
    expect(await screen.findByText('The correction of Category was revoked.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/annotations/31/revoke', 'POST')).toEqual([undefined]);
  });

  it('shows the history read-only to viewers', async () => {
    api({ role: 'viewer', annotations: [annotation()] });
    renderApp('/threads/7');

    expect(
      await within(await screen.findByRole('region', { name: 'Annotations' })).findByRole(
        'article',
        { name: 'Annotation of Category' },
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Correct/ })).not.toBeInTheDocument();
    expect(within(panel()).queryByRole('button')).not.toBeInTheDocument();
  });

  it('tells viewers who can correct when nothing is annotated', async () => {
    api({ role: 'viewer' });
    renderApp('/threads/7');

    expect(await screen.findByText(/Admins can review or correct the results/)).toBeInTheDocument();
  });

  it('speaks Chinese', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api({ language: 'zh-CN', annotations: [annotation()] });
    renderApp('/threads/7');

    const region = await screen.findByRole('region', { name: '标注' });
    const item = await within(region).findByRole('article', { name: '类别的标注' });
    expect(within(item).getByText('生效中')).toBeInTheDocument();
    expect(within(item).getByText('待确认')).toBeInTheDocument();
    expect(within(item).getByText(/^由你创建 ·/)).toBeInTheDocument();
    expect(within(region).getByRole('button', { name: /确认（1）/ })).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: '修正类别' }));
    const modal = await dialog();
    expect(within(modal).getByText('复核类别')).toBeInTheDocument();
    expect(within(modal).getByText('当前类别')).toBeInTheDocument();
    expect(within(modal).getByRole('combobox', { name: '复核后的类别' })).toBeInTheDocument();
    expect(within(modal).getByText(/不会发送给模型/)).toBeInTheDocument();
  });
});
