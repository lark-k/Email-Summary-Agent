import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { AnnotationItem } from '@/api/annotations';
import { annotation, annotationPage } from '@/test/annotations';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { renderApp } from '@/test/renderApp';
import { CATEGORIES, threadDetail } from '@/test/threads';

const threads = [
  {
    id: 7,
    subject: 'Renewal quote',
    last_customer_message_at: '2026-12-03T04:00:00Z',
    review_status: 'unlabeled',
  },
  {
    id: 8,
    subject: 'Another request',
    last_customer_message_at: null,
    review_status: 'unlabeled',
  },
];

const mine = annotation({
  field: 'business_label',
  reason: '',
  new_value: 'renew',
  is_license: true,
  license_label: 'renew',
  is_final: false,
  review_status: 'disputed',
});
const other = annotation({
  id: 32,
  created_by_id: 2,
  created_by_name: 'Bo',
  field: 'business_label',
  reason: '',
  new_value: 'demo',
  is_license: false,
  license_label: 'unclassified',
  platform_label: 'demo',
  is_final: false,
  review_status: 'disputed',
});

function openPage(initial: AnnotationItem[] = [], role = 'admin') {
  let rows = initial;
  const posts: unknown[] = [];
  const fetchMock = mockFetch({
    '/api/me': () =>
      jsonResponse({ id: 1, email: 'ada@example.com', name: 'Ada', role, language: 'en' }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/categories': () => jsonResponse(CATEGORIES),
    '/api/annotations/threads': (url) => {
      const disputed = url.searchParams.get('status') === 'disputed';
      const items = threads.filter(
        (row) =>
          row.subject.includes(url.searchParams.get('q') ?? '') &&
          (!disputed ||
            rows.some((vote) => vote.thread_id === row.id && vote.review_status === 'disputed')),
      );
      return jsonResponse({
        items,
        page: 1,
        page_size: 8,
        total: items.length,
        result_counts: { unlabeled: items.length, platform: 0, license: 0, disputed: 0 },
      });
    },
    '/api/annotations/threads/7': () =>
      jsonResponse({
        ...threadDetail(),
        predictions: {
          platform: { code: 'demo', scores: { demo: 0.823, inquiry: 0.11 }, unit: 'probability' },
          license: { code: 'reset', scores: { reset: -0.745, renew: -1.1 }, unit: 'decision' },
        },
      }),
    '/api/annotations/threads/8': () =>
      jsonResponse({
        ...threadDetail({ id: 8, subject: 'Another request' }),
        predictions: { platform: null, license: null },
      }),
    '/api/threads/8/annotations': () => jsonResponse(annotationPage([])),
    '/api/threads/7/annotations': (url, init) => {
      if (init.method !== 'POST') {
        const items =
          url.searchParams.get('view') === 'labels'
            ? rows.filter((row) => row.field === 'business_label')
            : rows;
        return jsonResponse(annotationPage(items));
      }
      const input = JSON.parse(String(init.body));
      posts.push(input);
      rows = [
        {
          ...mine,
          id: 50,
          reason: input.reason,
          is_license: input.is_license,
          new_value: input.value,
          license_label: input.is_license ? input.value : 'unclassified',
          platform_label: input.is_license ? null : input.value,
          is_final: true,
          review_status: 'labeled',
        },
      ];
      return jsonResponse(rows[0], 201);
    },
    '/api/annotations/32/adjudicate': () => {
      posts.push('adjudicate');
      rows = rows.map((row) => ({ ...row, is_final: row.id === 32, review_status: 'reviewed' }));
      return jsonResponse(rows[1]);
    },
    '/api/annotations/31/revoke': () => {
      posts.push('revoke');
      rows = [{ ...other, is_final: true, review_status: 'labeled' }];
      return jsonResponse({ ...mine, status: 'revoked' });
    },
  });
  renderApp('/annotations');
  return { posts, fetchMock };
}

describe('manual labeling', () => {
  it('keeps new mail unlabeled and the two-step form blank even when both models have results', async () => {
    const { posts } = openPage();
    const user = userEvent.setup();
    const suggestions = within(await screen.findByRole('region', { name: 'Model suggestions' }));
    const toggle = suggestions.getByRole('button', { name: 'Model suggestions' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText(/82.3%/)).toBeNull();
    await user.click(toggle);
    expect(suggestions.getByText('Probability 82.3%')).toBeVisible();
    expect(suggestions.getByText('Decision score -0.745')).toBeVisible();
    const form = within(screen.getByRole('region', { name: 'My label' }));
    expect(form.getAllByRole('radio', { checked: false })).toHaveLength(2);
    expect(form.getByRole('button', { name: 'Submit label' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Next' }));
    await user.click(await screen.findByRole('button', { name: 'Model suggestions' }));
    expect(screen.getAllByText('No prediction')).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
    expect(posts).toEqual([]);
  });

  it('lists all scores in the two original units in the comparison dialog', async () => {
    openPage();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Model suggestions' }));
    await user.click(screen.getByRole('button', { name: 'All scores' }));
    const scores = within(await screen.findByRole('dialog'));
    expect(scores.getByText('All scores')).toBeInTheDocument();
    expect(scores.getByText('-1.1')).toBeInTheDocument();
    expect(scores.getByText('11%')).toBeInTheDocument();
  });

  it('saves a changed reason on its own and clears drafts when changing conversations', async () => {
    const { posts } = openPage([{ ...mine, reason: 'Previous explanation' }]);
    const user = userEvent.setup();
    const reason = await screen.findByRole('textbox', { name: 'Reason' });
    expect(reason).toHaveValue('Previous explanation');
    expect(screen.getByRole('button', { name: 'Update label' })).toBeDisabled();
    await user.clear(reason);
    await user.type(reason, '  Explicit request for renewal  ');
    await user.keyboard('{Control>}{Enter}{/Control}');
    await waitFor(() =>
      expect(posts).toEqual([
        expect.objectContaining({
          value: 'renew',
          is_license: true,
          reason: 'Explicit request for renewal',
        }),
      ]),
    );
    await user.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByRole('textbox', { name: 'Reason' })).toHaveValue('');
    await user.type(screen.getByRole('textbox', { name: 'Reason' }), 'Unsubmitted draft');
    await user.click(screen.getByRole('button', { name: 'Previous' }));
    expect(await screen.findByRole('textbox', { name: 'Reason' })).toHaveValue(
      'Explicit request for renewal',
    );
  });

  it('shows only disagreements for review and removes an adjudicated conversation', async () => {
    const { posts } = openPage([
      { ...mine, reason: 'Asked to extend' },
      { ...other, reason: 'Asked for a demo' },
    ]);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Review disputes' }));
    const comparisons = within(await screen.findByRole('region', { name: 'Everyone’s labels' }));
    expect(screen.queryByRole('region', { name: 'My label' })).toBeNull();
    expect(comparisons.getByText('Asked to extend')).toBeVisible();
    const colleague = comparisons.getByText('Asked for a demo').closest('article')!;
    expect(screen.queryByRole('button', { name: /Another request/ })).toBeNull();
    await user.click(within(colleague).getByRole('button', { name: 'Adopt this choice' }));
    await user.click(
      within(await screen.findByRole('tooltip')).getByRole('button', { name: 'Adopt this choice' }),
    );
    expect(await screen.findByText('No disputes to review')).toBeVisible();
    expect(posts).toEqual(['adjudicate']);
  });

  it('clears incompatible filters when switching between pending and labeled conversations', async () => {
    const { fetchMock } = openPage();
    const user = userEvent.setup();
    const lastQuery = () => {
      const call = fetchMock.mock.calls
        .filter(([url]) => String(url).startsWith('/api/annotations/threads?'))
        .at(-1);
      return new URL(String(call?.[0]), 'http://localhost').searchParams;
    };
    const pick = async (filter: string, choice: string) => {
      await user.click(screen.getByRole('combobox', { name: filter }));
      await user.click(
        await screen.findByText(
          (value, element) =>
            value === choice && !!element?.classList.contains('ant-select-item-option-content'),
        ),
      );
    };
    expect(await screen.findByRole('group', { name: 'Label results' })).toHaveTextContent(
      'Unlabeled 2',
    );
    await pick('All statuses', 'Unlabeled');
    await waitFor(() => expect(lastQuery().get('status')).toBe('unlabeled'));
    await pick('Filter by label result', 'License');
    await waitFor(() => expect(lastQuery().get('business_line')).toBe('license'));
    expect(lastQuery().has('status')).toBe(false);
    await pick('All statuses', 'Disputed');
    await waitFor(() => expect(lastQuery().get('status')).toBe('disputed'));
    expect(lastQuery().has('business_line')).toBe(false);
  });

  it('opens the selected platform thread even when no customer timestamp exists', async () => {
    openPage();
    const user = userEvent.setup();
    const link = await screen.findByRole('link', { name: 'View thread' });
    expect(link).toHaveAttribute('href', '/threads/7');
    expect(link).toHaveAttribute('target', '_blank');
    expect(screen.queryByText(/Invalid Date/)).toBeNull();
    await user.click(screen.getByRole('button', { name: /Another request/ }));
    await waitFor(() =>
      expect(screen.getByRole('link', { name: 'View thread' })).toHaveAttribute(
        'href',
        '/threads/8',
      ),
    );
  });

  it('presents a blank sheet with 5 or 13 choices, clears the other branch and submits the chosen label', async () => {
    const { posts } = openPage();
    const user = userEvent.setup();
    const sheet = within(await screen.findByRole('region', { name: 'My label' }));
    expect(screen.getByText(/Please send a renewal quote/)).toBeVisible();
    expect(sheet.getAllByRole('radio')).toHaveLength(2);
    const submit = sheet.getByRole('button', { name: 'Submit label' });
    expect(submit).toBeDisabled();
    await user.click(sheet.getByRole('radio', { name: 'Yes' }));
    expect(sheet.getAllByRole('radio')).toHaveLength(7);
    await user.click(sheet.getByRole('radio', { name: 'Existing license renewal' }));
    expect(submit).toBeEnabled();
    await user.click(sheet.getByRole('radio', { name: 'No' }));
    expect(sheet.getAllByRole('radio')).toHaveLength(15);
    expect(submit).toBeDisabled();
    expect(sheet.queryByRole('radio', { name: 'Existing license renewal' })).toBeNull();
    await user.click(sheet.getByRole('radio', { name: 'Demo' }));
    await user.click(submit);
    expect(await screen.findByText('Non-License · Demo')).toBeVisible();
    expect(posts).toEqual([
      {
        stage: 'classification',
        field: 'business_label',
        is_license: false,
        value: 'demo',
        reason: '',
      },
    ]);
    expect(screen.getByText('Final decision')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Update label' })).toBeDisabled();
  });

  it('restores only my choice, shows both authors and lets a reviewer adjudicate', async () => {
    const { posts } = openPage([mine, other, annotation()]);
    const user = userEvent.setup();
    const choices = within(await screen.findByRole('region', { name: 'Everyone’s labels' }));
    expect(choices.getByText(/Labels disagree/)).toBeVisible();
    expect(screen.getByRole('radio', { name: 'Existing license renewal' })).toBeChecked();
    expect(choices.getByText('License · Existing license renewal')).toBeVisible();
    expect(choices.getByText(/Bo ·/)).toBeVisible();
    expect(await choices.findByText('Non-License · Demo')).toBeVisible();
    expect(choices.getAllByRole('button', { name: 'Revoke' })).toHaveLength(1);
    expect(choices.queryByText('Final decision')).toBeNull();
    const colleague = choices.getByText('Non-License · Demo').closest('article')!;
    await user.click(within(colleague).getByRole('button', { name: 'Adopt this choice' }));
    await user.click(
      within(await screen.findByRole('tooltip')).getByRole('button', { name: 'Adopt this choice' }),
    );
    await waitFor(() => expect(choices.getByText('Final decision')).toBeInTheDocument());
    expect(choices.queryByText(/Labels disagree/)).toBeNull();
    expect(posts).toEqual(['adjudicate']);
    await user.click(choices.getByRole('button', { name: 'Revoke' }));
    await user.click(
      within(await screen.findByRole('tooltip')).getByRole('button', { name: 'Revoke' }),
    );
    await waitFor(() =>
      expect(choices.queryByText('License · Existing license renewal')).toBeNull(),
    );
    expect(choices.getByText('Non-License · Demo')).toBeVisible();
    expect(posts).toEqual(['adjudicate', 'revoke']);
  });

  it('never copies a colleague’s choice or an unsaved selection into another thread', async () => {
    const { posts } = openPage([other]);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('radio', { name: 'Yes' }));
    await user.click(screen.getByRole('radio', { name: 'Free trial' }));
    await user.click(screen.getByRole('button', { name: /Another request/ }));
    expect(await screen.findByRole('button', { name: 'Submit label' })).toBeDisabled();
    expect(
      within(screen.getByRole('region', { name: 'My label' })).getAllByRole('radio'),
    ).toHaveLength(2);
    await user.click(screen.getByRole('button', { name: /Renewal quote/ }));
    await user.click(await screen.findByRole('radio', { name: 'Yes' }));
    await user.click(screen.getByRole('radio', { name: 'Unclassified' }));
    await user.click(screen.getByRole('button', { name: 'Submit label' }));
    await waitFor(() =>
      expect(posts).toEqual([
        {
          stage: 'classification',
          field: 'business_label',
          is_license: true,
          value: 'unclassified',
          reason: '',
        },
      ]),
    );
  });

  it('does not load the admin workspace for viewers', async () => {
    const { fetchMock } = openPage([], 'viewer');
    await screen.findByText('Access denied');
    expect(screen.queryByRole('heading', { name: 'Manual labeling' })).toBeNull();
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes('/api/annotations/threads')),
    ).toBe(false);
  });
});
