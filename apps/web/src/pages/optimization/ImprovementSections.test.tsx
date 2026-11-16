import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { BatchJob } from '@/api/batchJobs';
import type { SnapshotChange } from '@/api/configs';
import type { Comparison } from '@/api/evaluations';
import type { SuggestionItem } from '@/api/suggestions';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS } from '@/test/overview';
import {
  batchJob,
  comparison,
  configHistory,
  managedExample,
  metricsTrend,
  page,
  proposal,
  suggestion,
  suggestionDetail,
} from '@/test/optimization';
import { renderApp } from '@/test/renderApp';
import { CATEGORY_PRIORITIES, configStatus } from '@/test/settings';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'admin', language: 'en' };

type Route = Parameters<typeof mockFetch>[0][string];

const ACCEPTED: SuggestionItem = suggestion({
  id: 72,
  kind: 'domain_filter',
  status: 'accepted',
  payload: { target: 'domain', value: 'ads.example', action: 'block' },
  accepted_payload: { target: 'domain', value: 'ads.example', action: 'block' },
  decided_by_id: 1,
  decided_at: '2026-11-15T02:00:00Z',
  effective_config_id: 2,
  filter_entry_id: 5,
});

function api({
  role = 'admin',
  compare = comparison(),
  jobs = [batchJob()],
  routes = {},
}: {
  role?: string;
  compare?: Comparison;
  jobs?: BatchJob[];
  routes?: Record<string, Route>;
} = {}) {
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, role }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/configs': () => jsonResponse(configStatus({ pending: true })),
    '/api/settings/groups': () => jsonResponse(GROUPS),
    '/api/settings/priorities': () =>
      jsonResponse([
        ...CATEGORY_PRIORITIES,
        { category: 'quote_new', category_name: 'Quote( New)', priority: 'high' },
      ]),
    '/api/evaluations/comparison': () => jsonResponse(compare),
    '/api/evaluations/estimate': (url) =>
      jsonResponse({
        target: url.searchParams.get('target'),
        conversations: 6,
        tokens: 9000,
        allowed: true,
        reason: null,
        batch_size: 50,
      }),
    '/api/evaluations': () => jsonResponse(batchJob({ status: 'running' }), 202),
    '/api/batch-jobs': (url) =>
      jsonResponse(page(jobs.filter((job) => job.kind === url.searchParams.get('kind')))),
    '/api/batch-jobs/91/cancel': () => jsonResponse(batchJob({ cancel_requested: true })),
    '/api/configs/history': () => jsonResponse(configHistory()),
    '/api/configs/activate': () =>
      jsonResponse({ status: 'needs_signature', reasons: [], active: configStatus().active }),
    '/api/configs/discard': () => jsonResponse(restored()),
    '/api/configs/rollback': () => jsonResponse(restored()),
    ...routes,
  });
}

const restored = (unresolved: SnapshotChange[] = []) => ({
  active: configStatus().active,
  unresolved,
});

const requests = (fetchMock: ReturnType<typeof api>, path: string, method = 'POST') =>
  fetchMock.mock.calls
    .map(([input, init]) => ({ url: new URL(String(input), 'http://localhost'), init }))
    .filter(({ url, init }) => url.pathname === path && init?.method === method);

const bodies = (fetchMock: ReturnType<typeof api>, path: string) =>
  requests(fetchMock, path).map(({ init }) =>
    init?.body ? JSON.parse(String(init.body)) : undefined,
  );

const segment = (name: string) => screen.getByRole('radio', { name }).closest('label')!;
const row = (text: string) => screen.getByText(text).closest('tr')!;

describe('evaluation and activation', () => {
  it('compares the runs and activates a thinly backed candidate only with a signature', async () => {
    const fetchMock = api();
    renderApp('/optimization?section=evaluation');

    expect(await screen.findByText('Needs a signature')).toBeInTheDocument();
    expect(
      screen.getByText('Some categories have fewer than 20 evaluation cases.'),
    ).toBeInTheDocument();
    const f1 = row('Macro F1');
    expect(within(f1).getByText('0.800')).toBeInTheDocument();
    expect(within(f1).getByText('0.850')).toBeInTheDocument();
    expect(within(f1).getByText('Better')).toBeInTheDocument();
    const recall = (await screen.findByText('Recall · Quote( New)')).closest('tr')!;
    expect(within(recall).getByText('100%')).toBeInTheDocument();

    const activate = screen.getByRole('button', { name: /Activate candidate/ });
    expect(activate).toBeDisabled();
    await userEvent.type(screen.getByLabelText('Signed reason'), 'Reviewed by hand');
    await userEvent.click(activate);

    expect(
      await screen.findByText('The candidate configuration is now active.'),
    ).toBeInTheDocument();
    expect(bodies(fetchMock, '/api/configs/activate')).toEqual([
      { baseline_run_id: 81, candidate_run_id: 82, signature: 'Reviewed by hand' },
    ]);
  });

  it('starts an evaluation and stops a running one', async () => {
    const fetchMock = api({ jobs: [batchJob({ status: 'running', processed_count: 2 })] });
    renderApp('/optimization?section=evaluation');

    const candidate = await screen.findByRole('region', { name: 'Candidate' });
    expect(
      await within(candidate).findByText('6 evaluation cases · up to 9,000 tokens'),
    ).toBeInTheDocument();
    await userEvent.click(within(candidate).getByRole('button', { name: /Evaluate/ }));
    expect(
      await screen.findByText('The evaluation started. Its progress shows below.'),
    ).toBeInTheDocument();
    expect(bodies(fetchMock, '/api/evaluations')).toEqual([{ target: 'candidate' }]);

    expect(screen.getByText('2 of 6 processed')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Stop/ }));
    await waitFor(() => expect(requests(fetchMock, '/api/batch-jobs/91/cancel')).toHaveLength(1));
  });

  it('shows a failed gate without a way to sign through', async () => {
    api({
      compare: comparison({
        gate: {
          status: 'fail',
          reasons: ['recall_drop:quote_new'],
          comparable: true,
          sufficient: true,
        },
      }),
    });
    renderApp('/optimization?section=evaluation');

    expect(await screen.findByText('Recall dropped for Quote( New).')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Activate candidate/ })).toBeDisabled();
    expect(screen.getByText(/The gate does not allow activation yet/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Signed reason')).not.toBeInTheDocument();
  });

  it('keeps activation disabled when the runs are not comparable', async () => {
    api({
      compare: comparison({
        gate: {
          status: 'not_comparable',
          reasons: ['model_mismatch'],
          comparable: false,
          sufficient: false,
        },
      }),
    });
    renderApp('/optimization?section=evaluation');

    expect(await screen.findByText('The runs used different models.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Activate candidate/ })).toBeDisabled();
    expect(screen.queryByLabelText('Signed reason')).not.toBeInTheDocument();
  });

  it('asks for the missing run before comparing', async () => {
    api({ compare: comparison({ baseline: null, gate: null }) });
    renderApp('/optimization?section=evaluation');

    expect(
      await screen.findByText(
        /Evaluate the active configuration too, so the candidate has a baseline\./,
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText('Release gate')).not.toBeInTheDocument();
  });

  it('switches the confusion matrix between the runs', async () => {
    api();
    renderApp('/optimization?section=evaluation');

    const matrix = await screen.findByRole('table', {
      name: 'Evaluation cases by expected and predicted category',
    });
    expect(within(matrix).getByText('4')).toBeInTheDocument();
    await userEvent.click(segment('Active'));
    expect(within(matrix).getByText('3')).toBeInTheDocument();
  });

  it('discards the candidate after explaining that edits are taken back', async () => {
    let discarded = false;
    const fetchMock = api({
      routes: {
        '/api/configs/discard': () => {
          discarded = true;
          return jsonResponse(restored());
        },
        '/api/evaluations/comparison': () =>
          jsonResponse(
            discarded ? comparison({ candidate: null, proposed: null, gate: null }) : comparison(),
          ),
        '/api/evaluations/estimate': (url) =>
          discarded && url.searchParams.get('target') === 'candidate'
            ? jsonResponse(
                { error: { code: 'conflict', details: [{ code: 'candidate_missing' }] } },
                409,
              )
            : jsonResponse({
                target: url.searchParams.get('target'),
                conversations: 6,
                tokens: 9000,
                allowed: true,
                reason: null,
                batch_size: 50,
              }),
      },
    });
    renderApp('/optimization?section=evaluation');

    const candidate = await screen.findByRole('region', { name: 'Candidate' });
    expect(
      await within(candidate).findByText('6 evaluation cases · up to 9,000 tokens'),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Discard candidate/ }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/nothing to undo one by one/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Discard' }));

    expect(
      await screen.findByText('The candidate configuration was discarded.'),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: /Discard candidate/ })).not.toBeInTheDocument(),
    );
    expect(requests(fetchMock, '/api/configs/discard')).toHaveLength(1);
    expect(screen.queryByText(/There is no candidate configuration/)).not.toBeInTheDocument();
  });

  it('shows the newest history entries and expands to all of them', async () => {
    const [entry] = configHistory().entries;
    const entries = [1, 2, 3, 4, 5, 6].map((id) => ({
      ...entry!,
      id,
      signature: `Signed ${id}`,
    }));
    api({
      routes: { '/api/configs/history': () => jsonResponse(configHistory({ entries })) },
    });
    renderApp('/optimization?section=evaluation');

    expect(await screen.findByText('“Signed 4”')).toBeInTheDocument();
    expect(screen.queryByText('“Signed 5”')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Show all 6' }));
    expect(screen.getByText('“Signed 6”').closest('[tabindex="0"]')).toContainElement(
      screen.getByText('“Signed 1”'),
    );
    await userEvent.click(screen.getByRole('button', { name: 'Show fewer' }));
    expect(screen.queryByText('“Signed 6”')).not.toBeInTheDocument();
  });

  it('rolls back to an earlier configuration from the history', async () => {
    const fetchMock = api();
    renderApp('/optimization?section=evaluation');

    expect(await screen.findByText('“Checked by hand.”')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Roll back/ }));
    const dialog = await screen.findByRole('dialog');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Roll back' }));

    expect(await screen.findByText('The configuration was rolled back.')).toBeInTheDocument();
    expect(bodies(fetchMock, '/api/configs/rollback')).toEqual([{ effective_config_id: 0 }]);
  });

  it('lists what a rollback could not take back', async () => {
    api({
      routes: {
        '/api/configs/rollback': () =>
          jsonResponse(
            restored([
              { path: ['model', 'llm_model'], kind: 'changed', before: 'a', after: 'b' },
              { path: ['groups', 'billing@example.com'], kind: 'added', before: null, after: {} },
            ]),
          ),
      },
    });
    renderApp('/optimization?section=evaluation');

    await userEvent.click(await screen.findByRole('button', { name: /Roll back/ }));
    const confirm = await screen.findByRole('dialog');
    await userEvent.click(within(confirm).getByRole('button', { name: 'Roll back' }));

    const item = await screen.findByText('Model › llm_model');
    const notice = item.closest<HTMLElement>('[role="dialog"]')!;
    expect(within(notice).getByText(/could not be taken back/)).toBeInTheDocument();
    expect(within(notice).getByText('Groups › billing@example.com')).toBeInTheDocument();
    await userEvent.click(within(notice).getByRole('button', { name: 'Got it' }));
  });

  it('lets viewers read but not activate, discard or roll back', async () => {
    api({ role: 'viewer' });
    renderApp('/optimization?section=evaluation');

    expect(
      await screen.findByText('Only admins can activate a configuration.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Discard candidate/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Roll back/ })).not.toBeInTheDocument();
    const candidate = screen.getByRole('region', { name: 'Candidate' });
    expect(within(candidate).getByRole('button', { name: /Evaluate/ })).toBeDisabled();
  });
});

describe('example management', () => {
  it('lists the sets an example is in and disables it for the next candidate', async () => {
    const fetchMock = api({
      routes: {
        '/api/examples': (url) =>
          jsonResponse(
            page(
              url.searchParams.get('enabled') === 'false'
                ? []
                : [managedExample({ in_candidate: false })],
            ),
          ),
        '/api/examples/61/disable': () =>
          jsonResponse(managedExample({ disabled_at: '2026-11-16T00:00:00Z' })),
      },
    });
    renderApp('/optimization?section=examples');

    const item = (await screen.findByText('Quote request')).closest('tr')!;
    expect(within(item).getByText('Active')).toBeInTheDocument();
    expect(within(item).queryByText('Candidate')).not.toBeInTheDocument();
    await userEvent.click(within(item).getByRole('button', { name: /Disable/ }));
    expect(
      await screen.findByText('The example is left out of the next candidate.'),
    ).toBeInTheDocument();
    expect(requests(fetchMock, '/api/examples/61/disable')).toHaveLength(1);

    await userEvent.click(segment('Disabled'));
    expect(await screen.findByText('No examples here')).toBeInTheDocument();
    expect(
      requests(fetchMock, '/api/examples', 'GET').at(-1)!.url.searchParams.get('enabled'),
    ).toBe('false');
  });
});

describe('reprocess', () => {
  const routes: Record<string, Route> = {
    '/api/reprocess/estimate': () =>
      jsonResponse({ conversations: 3, tokens: 4500, allowed: true, reason: null, batch_size: 50 }),
    '/api/reprocess': () => jsonResponse(batchJob({ kind: 'reprocess', status: 'running' }), 202),
    '/api/reprocess/proposals': (url) =>
      jsonResponse(page(url.searchParams.get('status') === 'pending' ? [proposal()] : [])),
    '/api/reprocess/proposals/101/apply': () => jsonResponse(proposal({ status: 'applied' })),
  };

  it('starts a run for the chosen days after confirming', async () => {
    const fetchMock = api({ routes });
    renderApp('/optimization?section=reprocess');

    expect(await screen.findByText('3 threads · up to 4,500 tokens')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /^Reprocess$/ }));
    const dialog = await screen.findByRole('dialog');
    await userEvent.click(within(dialog).getByRole('button', { name: /Reprocess/ }));

    expect(
      await screen.findByText('Reprocessing started. Its progress shows below.'),
    ).toBeInTheDocument();
    const [body] = bodies(fetchMock, '/api/reprocess');
    expect(Object.keys(body as object).sort()).toEqual(['date_from', 'date_to']);
  });

  it('shows locked fields and applies the selected results', async () => {
    const fetchMock = api({ routes });
    renderApp('/optimization?section=reprocess');

    const item = (await screen.findByRole('link', { name: 'Quote request' })).closest('tr')!;
    expect(
      within(item).getByLabelText('Corrected by an annotation; applying keeps the current value.'),
    ).toBeInTheDocument();
    expect(within(item).getByText('Wants a new quote.')).toBeInTheDocument();
    await userEvent.click(within(item).getByRole('checkbox'));
    await userEvent.click(screen.getByRole('button', { name: /Apply 1/ }));

    expect(await screen.findByText('1 result was applied.')).toBeInTheDocument();
    expect(requests(fetchMock, '/api/reprocess/proposals/101/apply')).toHaveLength(1);
  });
});

describe('trends', () => {
  it('draws the weekly measures and the evaluation scores', async () => {
    api({ routes: { '/api/metrics/trend': () => jsonResponse(metricsTrend()) } });
    renderApp('/optimization?section=trend');

    expect(await screen.findByRole('img', { name: 'Weekly measures' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Evaluation scores' })).toBeInTheDocument();
    expect(within(row('Nov 2')).getByText('10%')).toBeInTheDocument();
    expect(within(row('Nov 9')).getByText('—')).toBeInTheDocument();
  });
});

describe('revoking a suggestion', () => {
  it('explains which list entry goes and sends the note', async () => {
    const fetchMock = api({
      routes: {
        '/api/suggestions': (url) =>
          jsonResponse(page(url.searchParams.get('status') === 'accepted' ? [ACCEPTED] : [])),
        '/api/suggestions/72': () => jsonResponse(suggestionDetail(ACCEPTED)),
        '/api/suggestions/72/revoke': () => jsonResponse({ ...ACCEPTED, status: 'revoked' }),
      },
    });
    renderApp('/optimization?section=suggestions');

    await screen.findByText('No suggestions are waiting');
    await userEvent.click(segment('Accepted'));
    await userEvent.click(await screen.findByRole('button', { name: 'Review' }));
    const dialog = await screen.findByRole('dialog');
    expect(
      await within(dialog).findByText(/Revoking removes ads.example from the list/),
    ).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText('Note (optional)'), 'Too broad');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Revoke' }));

    expect(await screen.findByText('The suggestion was revoked.')).toBeInTheDocument();
    expect(bodies(fetchMock, '/api/suggestions/72/revoke')).toEqual([{ note: 'Too broad' }]);
  });
});
