import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { PendingAnnotation } from '@/api/annotations';
import type { SuggestionItem } from '@/api/suggestions';
import i18n from '@/i18n';
import { confirmation } from '@/test/annotations';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS } from '@/test/overview';
import {
  configDiff,
  page,
  PENDING,
  SUGGESTIONS,
  suggestion,
  suggestionDetail,
} from '@/test/optimization';
import { renderApp } from '@/test/renderApp';
import { CATEGORIES, categoryItem, configStatus } from '@/test/settings';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'admin', language: 'en' };

type Route = Parameters<typeof mockFetch>[0][string];

const refused = (status: number, code: string, details: unknown[] = []) =>
  jsonResponse({ error: { code, details } }, status);

/** The improvement center API; confirmed annotations leave the pending list. */
function api({
  role = 'admin',
  language = 'en',
  pending = PENDING,
  suggestions = SUGGESTIONS,
  candidate = true,
  routes = {},
}: {
  role?: string;
  language?: string;
  pending?: PendingAnnotation[];
  suggestions?: SuggestionItem[];
  candidate?: boolean;
  routes?: Record<string, Route>;
} = {}) {
  let waiting = [...pending];
  const confirmRoutes = Object.fromEntries(
    pending.map((item) => [
      `/api/annotations/${item.id}/confirm`,
      () => {
        waiting = waiting.filter((other) => other.id !== item.id);
        return jsonResponse(confirmation({ annotation_id: item.id }), 201);
      },
    ]),
  );
  const suggestionRoutes = Object.fromEntries(
    suggestions.flatMap((item) => [
      [`/api/suggestions/${item.id}`, () => jsonResponse(suggestionDetail(item))],
      [`/api/suggestions/${item.id}/accept`, () => jsonResponse({ ...item, status: 'accepted' })],
      [`/api/suggestions/${item.id}/reject`, () => jsonResponse({ ...item, status: 'rejected' })],
    ]),
  );
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, role, language }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/configs': () => jsonResponse(configStatus({ pending: candidate })),
    '/api/configs/diff': () => jsonResponse(configDiff({ pending: candidate })),
    '/api/settings/groups': () => jsonResponse(GROUPS),
    '/api/categories': () =>
      jsonResponse([
        ...CATEGORIES,
        categoryItem({ id: 7, code: 'quote_new', name: 'Quote( New)', sort_order: 7 }),
      ]),
    '/api/annotations/pending': (url) => {
      const stage = url.searchParams.get('stage');
      return jsonResponse(page(waiting.filter((item) => !stage || item.stage === stage)));
    },
    '/api/suggestions': (url) => {
      const status = url.searchParams.get('status');
      return jsonResponse(page(suggestions.filter((item) => !status || item.status === status)));
    },
    '/api/suggestions/mine': () => jsonResponse({ created: 1, refreshed: 2, stale: 0 }),
    ...confirmRoutes,
    ...suggestionRoutes,
    ...routes,
  });
}

const requests = (fetchMock: ReturnType<typeof api>, path: string, method?: string) =>
  fetchMock.mock.calls
    .map(([input, init]) => ({ url: new URL(String(input), 'http://localhost'), init }))
    .filter(({ url, init }) => url.pathname === path && (!method || init?.method === method));

const bodies = (fetchMock: ReturnType<typeof api>, path: string) =>
  requests(fetchMock, path, 'POST').map(({ init }) =>
    init?.body ? JSON.parse(String(init.body)) : undefined,
  );

const row = (text: string) => screen.getByText(text).closest('tr')!;
const segment = (name: string) => screen.getByRole('radio', { name }).closest('label')!;

describe('improvement center', () => {
  it('opens confirmations for an old examples bookmark without fetching the removed endpoint', async () => {
    const fetchMock = api();
    renderApp('/optimization?section=examples');
    expect(
      await screen.findByRole('heading', { name: /2 annotations awaiting confirmation/ }),
    ).toBeInTheDocument();
    expect(requests(fetchMock, '/api/examples')).toHaveLength(0);
  });

  it('shows accepted categories without a before and after comparison', async () => {
    api({
      pending: [
        { ...PENDING[0]!, action: 'accept', old_value: 'quote_new', new_value: 'quote_new' },
      ],
    });
    renderApp('/optimization');
    expect(await screen.findByText('Category confirmed · Quote( New)')).toBeInTheDocument();
    expect(screen.queryByText('Quote( New)')).not.toBeInTheDocument();
  });

  it('opens on annotation purposes and moves between sections through the URL', async () => {
    api();
    const { router } = renderApp('/optimization');

    expect(
      await screen.findByRole('heading', { name: /2 annotations awaiting confirmation/ }),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /^Annotation purposes/ })).toHaveAttribute(
      'aria-current',
      'page',
    );

    await userEvent.click(screen.getByRole('link', { name: /^Suggestions/ }));
    await waitFor(() => expect(router.state.location.search).toBe('?section=suggestions'));
    expect(await screen.findByRole('heading', { name: /2 suggestions/ })).toBeInTheDocument();

    await userEvent.click(screen.getByRole('link', { name: /^Candidate changes/ }));
    await waitFor(() => expect(router.state.location.search).toBe('?section=changes'));
    expect(
      await screen.findByRole('heading', { name: 'Candidate configuration' }),
    ).toBeInTheDocument();
  });

  it('is in the navigation and translated in Chinese', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api({ language: 'zh-CN' });
    renderApp('/optimization');

    expect(await screen.findByRole('heading', { name: /2 条标注待确认/ })).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: /优化中心/ }).length).toBeGreaterThan(0);
    expect(screen.getByRole('link', { name: /^建议/ })).toBeInTheDocument();
  });
});

describe('annotation purposes', () => {
  it('lists pending corrections with their thread and the purpose the thread already serves', async () => {
    api();
    renderApp('/optimization');

    await screen.findByText('Quote request');
    expect(await within(row('Quote request')).findByText('Quote( Extend)')).toBeInTheDocument();
    expect(within(row('Quote request')).getByText('Quote( New)')).toBeInTheDocument();
    expect(within(row('Quote request')).getByRole('link')).toHaveAttribute('href', '/threads/7');
    expect(within(row('Renewal due Friday')).getByText(/used for evaluation/i)).toBeInTheDocument();
    expect(within(row('Renewal due Friday')).getByText('No reason given')).toBeInTheDocument();
  });

  it('filters by stage', async () => {
    const fetchMock = api();
    renderApp('/optimization');
    await screen.findByText('Quote request');

    await userEvent.click(segment('Priority'));

    expect(
      await screen.findByRole('heading', { name: /1 annotation awaiting/ }),
    ).toBeInTheDocument();
    expect(screen.queryByText('Quote request')).not.toBeInTheDocument();
    expect(
      requests(fetchMock, '/api/annotations/pending').at(-1)!.url.searchParams.get('stage'),
    ).toBe('priority');
  });

  it('keeps the entire selection pending if a group conflicts', async () => {
    const fetchMock = api({
      routes: {
        '/api/annotations/confirm-batch': () =>
          refused(409, 'conflict', [{ code: 'cross_purpose_duplicate' }]),
      },
    });
    renderApp('/optimization');
    await screen.findByText('Quote request');
    const submit = screen.getByRole('button', { name: /Confirm 0 annotations/ });
    expect(submit).toBeDisabled();

    await userEvent.click(within(row('Renewal due Friday')).getByRole('checkbox'));
    await userEvent.click(within(row('Quote request')).getByRole('checkbox'));
    await userEvent.click(segment('Training'));
    await userEvent.click(screen.getByRole('button', { name: /Confirm 2 annotations/ }));

    expect(await screen.findByText('2 annotations were not confirmed')).toBeInTheDocument();
    expect(bodies(fetchMock, '/api/annotations/confirm-batch')).toEqual([
      { annotation_ids: expect.arrayContaining([31, 32]), purpose: 'train' },
    ]);
    expect(screen.getByRole('heading', { name: /2 annotations awaiting/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Confirm 2 annotations/ })).toBeEnabled();
  });

  it('shows manual choices separately and submits one automatic batch', async () => {
    const fetchMock = api({
      pending: [
        {
          ...PENDING[0]!,
          field: 'business_label',
          is_license: true,
          license_label: 'unclassified',
        },
        {
          ...PENDING[1]!,
          field: 'business_label',
          is_license: false,
          license_label: 'unclassified',
          platform_label: 'quote_new',
        },
      ],
      routes: {
        '/api/annotations/confirm-batch': () =>
          jsonResponse([confirmation(), confirmation({ annotation_id: 32, purpose: 'eval' })]),
      },
    });
    renderApp('/optimization');
    expect(await screen.findByText('License · Unclassified')).toBeInTheDocument();
    expect(await screen.findByText('Non-License · Quote( New)')).toBeInTheDocument();
    await userEvent.click(within(row('Quote request')).getByRole('checkbox'));
    await userEvent.click(within(row('Renewal due Friday')).getByRole('checkbox'));
    await userEvent.click(screen.getByRole('button', { name: /Confirm 2 annotations/ }));
    expect(await screen.findByText('2 annotations were confirmed.')).toBeInTheDocument();
    expect(bodies(fetchMock, '/api/annotations/confirm-batch')).toEqual([
      { annotation_ids: expect.arrayContaining([31, 32]) },
    ]);
  });

  it('leaves the purpose to the automatic split by default', async () => {
    const fetchMock = api();
    renderApp('/optimization');
    await screen.findByText('Quote request');

    await userEvent.click(within(row('Quote request')).getByRole('checkbox'));
    await userEvent.click(screen.getByRole('button', { name: /Confirm 1 annotation/ }));

    expect(await screen.findByText('1 annotation was confirmed.')).toBeInTheDocument();
    expect(bodies(fetchMock, '/api/annotations/31/confirm')).toEqual([undefined]);
  });

  it('says when nothing is waiting', async () => {
    api({ pending: [] });
    renderApp('/optimization');

    expect(await screen.findByText('No annotations are waiting')).toBeInTheDocument();
  });

  it('denies viewers access to this management page', async () => {
    api({ role: 'viewer' });
    renderApp('/optimization');
    expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeInTheDocument();
  });
});

describe('suggestions', () => {
  it('lists pending suggestions in words and can show every status', async () => {
    const fetchMock = api({
      suggestions: [...SUGGESTIONS, suggestion({ id: 73, status: 'rejected' })],
    });
    renderApp('/optimization?section=suggestions');

    await screen.findByText('Tell Quote( Extend) apart from Quote( New)');
    expect(screen.getByText('Block mail from ads.example')).toBeInTheDocument();
    expect(within(row('Block mail from ads.example')).getByText('2 threads')).toBeInTheDocument();
    expect(requests(fetchMock, '/api/suggestions').at(-1)!.url.searchParams.get('status')).toBe(
      'pending',
    );

    await userEvent.click(segment('All'));

    expect(await screen.findByRole('heading', { name: /3 suggestions/ })).toBeInTheDocument();
    expect(requests(fetchMock, '/api/suggestions').at(-1)!.url.searchParams.has('status')).toBe(
      false,
    );
  });

  it('accepts a distinction with the rule reworded', async () => {
    const fetchMock = api();
    renderApp('/optimization?section=suggestions');
    await screen.findByText('Tell Quote( Extend) apart from Quote( New)');

    await userEvent.click(
      within(row('Tell Quote( Extend) apart from Quote( New)')).getByRole('button', {
        name: 'Review',
      }),
    );
    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('link', { name: 'Thread #7' })).toHaveAttribute(
      'href',
      '/threads/7',
    );
    const rule = within(dialog).getByRole('textbox', { name: 'Instruction for the model' });
    expect(rule).toHaveValue('Adding seats for a new team is a new quote.');

    await userEvent.clear(rule);
    expect(within(dialog).getByText('Enter the instruction.')).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Accept' })).toBeDisabled();
    await userEvent.type(rule, 'Seats for a new team mean a new quote.');
    await userEvent.type(
      within(dialog).getByRole('textbox', { name: 'Note (optional)' }),
      'Matches sales',
    );
    await userEvent.click(within(dialog).getByRole('button', { name: 'Accept' }));

    expect(
      await screen.findByText('The suggestion was added to the candidate configuration.'),
    ).toBeInTheDocument();
    expect(bodies(fetchMock, '/api/suggestions/71/accept')).toEqual([
      { rule: 'Seats for a new team mean a new quote.', note: 'Matches sales' },
    ]);
  });

  it('accepts the generated rule as is and rejects another', async () => {
    const fetchMock = api();
    renderApp('/optimization?section=suggestions');
    await screen.findByText('Tell Quote( Extend) apart from Quote( New)');

    await userEvent.click(
      within(row('Tell Quote( Extend) apart from Quote( New)')).getByRole('button', {
        name: 'Review',
      }),
    );
    const dialog = await screen.findByRole('dialog');
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Accept' }));
    await screen.findByText('The suggestion was added to the candidate configuration.');

    await userEvent.click(
      within(row('Block mail from ads.example')).getByRole('button', { name: 'Review' }),
    );
    const next = (await screen.findAllByRole('dialog')).at(-1)!;
    await userEvent.click(await within(next).findByRole('button', { name: 'Reject' }));

    expect(await screen.findByText('The suggestion was rejected.')).toBeInTheDocument();
    expect(bodies(fetchMock, '/api/suggestions/71/accept')).toEqual([{}]);
    expect(bodies(fetchMock, '/api/suggestions/72/reject')).toEqual([{}]);
  });

  it('shows why a decision was refused', async () => {
    api({
      routes: {
        '/api/suggestions/72/reject': () =>
          refused(409, 'conflict', [{ code: 'suggestion_already_decided' }]),
      },
    });
    renderApp('/optimization?section=suggestions');
    await screen.findByText('Block mail from ads.example');

    await userEvent.click(
      within(row('Block mail from ads.example')).getByRole('button', { name: 'Review' }),
    );
    const dialog = await screen.findByRole('dialog');
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Reject' }));

    expect(
      await screen.findByText('This suggestion was already accepted or rejected.'),
    ).toBeInTheDocument();
    expect(screen.queryByText('The suggestion was rejected.')).not.toBeInTheDocument();
  });

  it('mines now', async () => {
    const fetchMock = api({ suggestions: [] });
    renderApp('/optimization?section=suggestions');

    expect(await screen.findByText('No suggestions are waiting')).toBeInTheDocument();
    await userEvent.click(screen.getAllByRole('button', { name: 'Mine now' })[0]!);

    expect(
      await screen.findByText('Mining finished: 1 new, 2 refreshed, 0 out of date.'),
    ).toBeInTheDocument();
    expect(requests(fetchMock, '/api/suggestions/mine', 'POST')).toHaveLength(1);
  });

  it('denies viewers access to this management page', async () => {
    api({ role: 'viewer' });
    renderApp('/optimization');
    expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeInTheDocument();
  });
});

describe('candidate changes', () => {
  it('compares the candidate with the active configuration', async () => {
    api();
    renderApp('/optimization?section=changes');

    expect(await screen.findByText('a1b2c3d4')).toBeInTheDocument();
    expect(screen.getByText('ffee0011')).toBeInTheDocument();

    const filters = screen.getByRole('region', { name: 'Allow and block lists' });
    expect(within(filters).getByText('block › domain')).toBeInTheDocument();
    expect(within(filters).getByText('ads.example').closest('li')).toHaveAttribute(
      'data-delta',
      'added',
    );
    expect(within(filters).queryByText('spam.example')).not.toBeInTheDocument();

    const groups = screen.getByRole('region', { name: 'Groups' });
    expect(within(groups).getByText('Sales EMEA')).toBeInTheDocument();

    expect(screen.getByText('Setting changes').previousElementSibling).toHaveTextContent('2');
    expect(screen.queryByText('Example set')).not.toBeInTheDocument();
  });

  it('says when there is no candidate', async () => {
    api({ candidate: false });
    renderApp('/optimization?section=changes');

    expect(await screen.findByText('No candidate configuration')).toBeInTheDocument();
    expect(screen.queryByText('Example set')).not.toBeInTheDocument();
  });
});
