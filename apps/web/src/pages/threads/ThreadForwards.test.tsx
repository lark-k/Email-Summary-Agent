import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { ForwardInput, ForwardItem, ForwardPreview } from '@/api/forwards';
import { annotationPage } from '@/test/annotations';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { renderApp } from '@/test/renderApp';
import { message, threadDetail } from '@/test/threads';

const BASE = '/api/threads/7/forwards';
const USER = { id: 1, name: 'Ada Buyer', email: 'ada@example.com' };
const COLLEAGUE = { id: 2, name: 'Sam Sales', email: 'sam@example.com' };
const REVIEWER = { id: 3, name: 'Review Lead', email: 'lead@example.com' };
const WHEN = '2026-11-12T02:30:00Z';
const MAIL = message();
const RECIPIENTS = ['sam@example.com', 'team@example.com'];

const PREVIEW: ForwardPreview = {
  preview_id: '096f6d4e-4b9b-4c24-b5cf-5fbd7ba9d678',
  messages: [
    {
      id: MAIL.id,
      from_name: MAIL.from_name,
      from_address: MAIL.from_address,
      sender_kind: MAIL.sender_kind,
      sent_at: WHEN,
      subject: 'Original quote',
      body_text: 'Customer email in the preview.',
      attachments: [
        { filename: 'approved-quote.pdf', content_type: 'application/pdf', size: 1024 },
      ],
    },
    {
      id: 72,
      from_name: 'Ann Sales',
      from_address: 'ann@example.com',
      sender_kind: 'internal',
      sent_at: WHEN,
      subject: 'Re: original quote',
      body_text: 'Internal reply in the preview.',
      attachments: [],
    },
  ],
  recipients: RECIPIENTS,
  subject: 'Original quote',
  text: null,
  refusal: null,
};

function api({
  role = 'viewer',
  refusal = null,
  records = [],
  loseFirstResponse = false,
}: {
  role?: 'admin' | 'viewer';
  refusal?: string | null;
  records?: ForwardItem[];
  loseFirstResponse?: boolean;
} = {}) {
  let history = records;
  const decide = (status: 'sent' | 'rejected') => {
    const [item] = history;
    const reviewed: ForwardItem = {
      ...item!,
      status,
      reviewer: REVIEWER,
      reviewed_at: WHEN,
      deliveries: item!.deliveries.map((delivery) =>
        status === 'sent' ? { ...delivery, status: 'sent', sent_at: WHEN } : delivery,
      ),
    };
    history = [reviewed];
    return jsonResponse(reviewed);
  };
  return mockFetch({
    '/api/me': () => jsonResponse({ ...USER, role, language: 'en' }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', database: 'ok', version: '0.1.0' }),
    '/api/threads/7': () => jsonResponse(threadDetail()),
    '/api/threads/7/annotations': () => jsonResponse(annotationPage([])),
    [`${BASE}/recipients`]: () =>
      jsonResponse({
        users: [COLLEAGUE],
        scopes: [{ id: 5, name: 'Sales desk' }],
        groups: [{ id: 4, name: 'Team', address: 'team@example.com' }],
      }),
    [`${BASE}/preview`]: (_, init) => {
      const choice = JSON.parse(String(init.body)) as ForwardInput;
      return jsonResponse({
        ...PREVIEW,
        messages: choice.message_id === null ? PREVIEW.messages : PREVIEW.messages.slice(0, 1),
        refusal,
      });
    },
    [BASE]: (_, init) => {
      if (init.method !== 'POST') return jsonResponse(history);
      if (loseFirstResponse && history.length > 0) return jsonResponse(history[0], 201);
      const choice = JSON.parse(String(init.body)) as ForwardInput;
      const item: ForwardItem = {
        id: 9,
        message_id: choice.message_id,
        target: choice.message_id === null ? 'thread' : 'message',
        requester: USER,
        reviewer: null,
        review_required: choice.review,
        status: choice.review ? 'pending_review' : 'sent',
        subject: PREVIEW.subject,
        error_code: null,
        created_at: WHEN,
        reviewed_at: null,
        deliveries: RECIPIENTS.map((recipient, id) => ({
          id,
          recipient,
          status: choice.review ? 'pending' : 'sent',
          error_code: null,
          sent_at: choice.review ? null : WHEN,
        })),
      };
      history = [item];
      if (loseFirstResponse) return jsonResponse({ error: { code: 'internal_error' } }, 500);
      return jsonResponse(item, 201);
    },
    '/api/forwards/9/approve': () => decide('sent'),
    '/api/forwards/9/reject': () => decide('rejected'),
  });
}

async function select(dialog: HTMLElement, field: string, label: string) {
  const input = within(dialog).getByRole('combobox', { name: field });
  await userEvent.click(input);
  await userEvent.type(input, label);
  await userEvent.click(
    await screen.findByText(
      (text, node) =>
        !!node?.classList.contains('ant-select-item-option-content') && text.includes(label),
    ),
  );
  await userEvent.tab();
}

describe('forwarding from a thread', () => {
  it('reuses the same preview if the first send response could not be confirmed', async () => {
    const fetch = api({ loseFirstResponse: true });
    renderApp('/threads/7');
    await userEvent.click(await screen.findByRole('button', { name: 'Forward thread' }));
    const dialog = await screen.findByRole('dialog');
    await select(dialog, 'Colleagues', 'Sam');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Preview forward' }));
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Send forward' }));
    expect(
      await within(dialog).findByText(/The submission could not be confirmed/),
    ).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Send forward' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    const submissions = fetch.mock.calls
      .filter(([url, init]) => url === BASE && init?.method === 'POST')
      .map(([, init]) => JSON.parse(String(init?.body)));
    expect(submissions).toHaveLength(2);
    expect(submissions[1]).toEqual(submissions[0]);
    expect(submissions[1]).toMatchObject({ expected: { preview_id: PREVIEW.preview_id } });
  });

  it('previews only the returned messages with their attachments and submits for approval', async () => {
    const fetch = api();
    renderApp('/threads/7');
    await userEvent.click(await screen.findByRole('button', { name: 'Forward thread' }));
    const dialog = await screen.findByRole('dialog');
    await select(dialog, 'Colleagues', 'Sam');
    await select(dialog, 'Department scope', 'Sales desk');
    await select(dialog, 'Mail group', 'Team');
    await userEvent.click(within(dialog).getByRole('switch', { name: 'Require approval' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Preview forward' }));

    const preview = await within(dialog).findByRole('region', { name: 'Preview forward' });
    expect(within(preview).getByText('Customer email in the preview.')).toBeInTheDocument();
    expect(within(preview).getByText('Internal reply in the preview.')).toBeInTheDocument();
    expect(within(preview).getByText(/approved-quote.pdf/)).toBeInTheDocument();
    expect(within(preview).getByText(/sam@example.com.*team@example.com/)).toBeInTheDocument();
    expect(preview).not.toHaveTextContent('Automatic reply: away');
    expect(within(dialog).queryByRole('combobox', { name: 'Colleagues' })).toBeNull();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Edit forward options' }));
    expect(within(dialog).getByRole('switch', { name: 'Require approval' })).toBeChecked();
    expect(within(dialog).queryByRole('button', { name: 'Submit for approval' })).toBeNull();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Preview forward' }));
    await within(dialog).findByRole('region', { name: 'Preview forward' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Submit for approval' }));

    const history = screen.getByRole('region', { name: 'Forwarding history' });
    expect(await within(history).findByText('Awaiting approval')).toBeInTheDocument();
    expect(within(history).getByText(/Ada Buyer/)).toBeInTheDocument();
    expect(within(history).getByText('team@example.com')).toBeInTheDocument();
    expect(within(history).queryByRole('button', { name: 'Approve and send' })).toBeNull();
    const posted = fetch.mock.calls.find(([url, init]) => url === BASE && init?.method === 'POST');
    expect(JSON.parse(String(posted?.[1]?.body))).toEqual({
      message_id: null,
      user_ids: [2],
      scope_id: 5,
      group_id: 4,
      review: true,
      expected: {
        preview_id: PREVIEW.preview_id,
        message_ids: [MAIL.id, 72],
        recipients: RECIPIENTS,
      },
    });
  });

  it('previews one message and blocks sending when the original is missing', async () => {
    const fetch = api({ refusal: 'original_missing' });
    renderApp('/threads/7');
    const cards = await screen.findAllByRole('article', { name: 'Message from Nina Buyer' });
    await userEvent.click(within(cards[0]!).getByRole('button', { name: 'Forward message' }));
    const dialog = await screen.findByRole('dialog');
    await select(dialog, 'Colleagues', 'Sam');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Preview forward' }));
    expect(
      await within(dialog).findByText(/The original message is not available/),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText('Internal reply in the preview.')).toBeNull();
    expect(within(dialog).queryByRole('button', { name: 'Send forward' })).toBeNull();
    const posted = fetch.mock.calls.find(([url]) => url === `${BASE}/preview`);
    expect(JSON.parse(String(posted?.[1]?.body))).toMatchObject({ message_id: MAIL.id });
    expect(fetch.mock.calls.some(([url, init]) => url === BASE && init?.method === 'POST')).toBe(
      false,
    );
  });

  it.each([
    { action: 'Approve and send', result: 'Approved', recipientStatus: 'Sent' },
    { action: 'Reject', result: 'Rejected', recipientStatus: 'Not sent' },
  ])(
    'records the reviewer and delivery result after $action',
    async ({ action, result, recipientStatus }) => {
      api({
        role: 'admin',
        records: [
          {
            id: 9,
            message_id: null,
            target: 'thread',
            requester: USER,
            reviewer: null,
            review_required: true,
            status: 'pending_review',
            subject: 'Original quote',
            error_code: null,
            created_at: WHEN,
            reviewed_at: null,
            deliveries: [
              {
                id: 1,
                recipient: 'sam@example.com',
                status: 'pending',
                error_code: null,
                sent_at: null,
              },
            ],
          },
        ],
      });
      renderApp('/threads/7');
      const history = await screen.findByRole('region', { name: 'Forwarding history' });
      await userEvent.click(await within(history).findByRole('button', { name: action }));
      const confirmation = await screen.findByRole('tooltip');
      await userEvent.click(within(confirmation).getByRole('button', { name: action }));
      await waitFor(() => expect(history).toHaveTextContent(`Review Lead · ${result}`));
      const deliveries = within(history).getByRole('list', { name: 'Actual recipients' });
      expect(within(deliveries).getByText('sam@example.com')).toBeInTheDocument();
      expect(within(deliveries).getByText(recipientStatus)).toBeInTheDocument();
    },
  );
});
