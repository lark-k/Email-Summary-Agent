import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { BatchJob } from '@/api/batchJobs';
import type { SnapshotChange } from '@/api/configs';
import type { Comparison, LicenseReport } from '@/api/evaluations';
import type { SuggestionItem } from '@/api/suggestions';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS } from '@/test/overview';
import {
  batchJob,
  comparison,
  configHistory,
  evalRun,
  metricsTrend,
  page,
  proposal,
  suggestion,
  suggestionDetail,
} from '@/test/optimization';
import { renderApp } from '@/test/renderApp';
import { CATEGORIES, categoryItem, configStatus } from '@/test/settings';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'admin', language: 'en' };

const licenseReport: LicenseReport = {
  count: 10,
  license: 4,
  shared_count: 6,
  correct_dispatch: 3,
  missed: 1,
  wrong_class: 0,
  false_dispatch: 1,
  macro_f1: 0.6666667,
  confusion: {
    activation: { activation: 1 },
    reset: { reset: 1 },
    trial: { trial: 1 },
    renew: { unclassified: 1 },
    unclassified: { unclassified: 5, trial: 1 },
  },
  dataset_version: 'a'.repeat(64),
  created_at: '2026-11-15T03:30:00Z',
  supplemented: true,
};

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
    '/api/categories': () =>
      jsonResponse([
        ...CATEGORIES,
        categoryItem({ id: 7, code: 'quote_new', name: 'Quote( New)', sort_order: 7 }),
      ]),
    '/api/evaluations/comparison': () => jsonResponse(compare),
    '/api/evaluations/estimate': (url) =>
      jsonResponse({
        target: url.searchParams.get('target'),
        conversations: 6,
        tokens: 9000,
        uses_token_budget: true,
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
    const f1 = screen.getByRole('rowheader', { name: 'Macro F1' }).closest('tr')!;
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
    const fetchMock = api({
      jobs: [
        batchJob({
          status: 'running',
          effective_config_id: 1,
          estimated_count: 492,
          processed_count: 112,
          params: { batch_size: 50 },
        }),
      ],
    });
    renderApp('/optimization?section=evaluation');

    const candidate = await screen.findByRole('region', { name: 'Candidate' });
    expect(
      await within(candidate).findByText('6 evaluation cases · up to 9,000 tokens'),
    ).toBeInTheDocument();
    await userEvent.click(within(candidate).getByRole('button', { name: /Evaluate/ }));
    expect(
      await screen.findByText('The evaluation started. Its progress shows below.'),
    ).toBeInTheDocument();
    expect(bodies(fetchMock, '/api/evaluations')).toEqual([
      { target: 'candidate', multiple_batches: true, effective_config_id: 2 },
    ]);

    expect(
      within(screen.getByRole('region', { name: 'Active' })).getByRole('button', {
        name: 'Running',
      }),
    ).toBeDisabled();
    expect(screen.getByText(/Batch 3 of 10/)).toBeInTheDocument();
    expect(screen.getByText('112 of 492 processed')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Stop/ }));
    await waitFor(() => expect(requests(fetchMock, '/api/batch-jobs/91/cancel')).toHaveLength(1));
  });

  it('uses the same pinned multi-batch plan for preview and start without a candidate or a paid summary', async () => {
    const fetchMock = api({
      compare: comparison({ candidate: null, baseline: null, proposed: null, gate: null }),
      jobs: [],
      routes: {
        '/api/evaluations/estimate': (url) => {
          const params = url.searchParams;
          const allowed =
            params.get('multiple_batches') === 'true' &&
            params.get('effective_config_id') === '1' &&
            params.get('target') === 'active';
          return jsonResponse({
            target: 'active',
            conversations: 492,
            tokens: 1410900,
            uses_token_budget: false,
            allowed,
            reason: allowed ? null : 'batch_size',
            batch_size: 50,
          });
        },
      },
    });
    renderApp('/optimization?section=evaluation');
    expect(
      await screen.findByText('10 batches of up to 50 · 42 in the last batch'),
    ).toBeInTheDocument();
    expect(screen.getByText('492 evaluation cases · simulated summaries')).toBeInTheDocument();
    expect(screen.queryByText(/tokens/i)).not.toBeInTheDocument();
    expect(screen.queryByText('Comparison and gate')).not.toBeInTheDocument();
    expect(screen.queryByText('Confusion matrix')).not.toBeInTheDocument();
    expect(screen.getByText('No candidate configuration')).toBeInTheDocument();
    const active = screen.getByRole('region', { name: 'Active' });
    await userEvent.click(within(active).getByRole('button', { name: /Evaluate/ }));
    await waitFor(() =>
      expect(bodies(fetchMock, '/api/evaluations')).toEqual([
        { target: 'active', multiple_batches: true, effective_config_id: 1 },
      ]),
    );
    expect(
      requests(fetchMock, '/api/evaluations/estimate', 'GET').every(
        ({ url }) => url.searchParams.get('target') === 'active',
      ),
    ).toBe(true);
  });

  it('keeps a paid budget refusal and an empty candidate disabled even with batching', async () => {
    api({
      routes: {
        '/api/evaluations/estimate': (url) => {
          const target = url.searchParams.get('target');
          const empty = target === 'candidate';
          return jsonResponse({
            target,
            conversations: empty ? 0 : 100,
            tokens: empty ? 0 : 5000,
            uses_token_budget: true,
            allowed: empty,
            reason: empty ? null : 'budget',
            batch_size: 50,
          });
        },
      },
    });
    renderApp('/optimization?section=evaluation');
    expect(await screen.findByText(/100 threads need up to 5,000 tokens/)).toBeInTheDocument();
    expect(screen.getByText('2 batches of up to 50')).toBeInTheDocument();
    expect(await screen.findByText(/No evaluation cases yet/)).toBeInTheDocument();
    for (const name of ['Active', 'Candidate']) {
      expect(
        within(screen.getByRole('region', { name })).getByRole('button', { name: /Evaluate/ }),
      ).toBeDisabled();
    }
  });

  it('reports a budget refusal returned after a successful preview', async () => {
    api({
      jobs: [],
      routes: {
        '/api/evaluations': () =>
          jsonResponse(
            batchJob({
              status: 'rejected',
              reason: 'budget',
              estimated_count: 6,
              estimated_tokens: 9000,
            }),
            202,
          ),
      },
    });
    renderApp('/optimization?section=evaluation');
    const active = await screen.findByRole('region', { name: 'Active' });
    await within(active).findByText('6 evaluation cases · up to 9,000 tokens');
    await userEvent.click(within(active).getByRole('button', { name: /Evaluate/ }));
    expect(await screen.findByText(/6 threads need up to 9,000 tokens/)).toBeInTheDocument();
    expect(screen.queryByText(/The evaluation started/)).not.toBeInTheDocument();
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
          reasons: ['model_mismatch', 'workflow_predictions_missing'],
          comparable: false,
          sufficient: false,
        },
      }),
    });
    renderApp('/optimization?section=evaluation');

    expect(await screen.findByText('The runs used different models.')).toBeInTheDocument();
    expect(screen.getByText(/A run lacks platform or License predictions/)).toBeInTheDocument();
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

  it('shows both business lines and switches the matrix without starting another evaluation', async () => {
    const fetchMock = api({
      jobs: [batchJob({ effective_config_id: 1, eval_run_id: 81 })],
      compare: comparison({
        candidate: null,
        proposed: null,
        gate: null,
        baseline: evalRun({ license_report: licenseReport }),
        license_reference: { config_ids: [1], count: 3846, folds: 5, macro_f1: 0.9150227 },
      }),
      routes: {
        '/api/evaluations/estimate': () =>
          jsonResponse({
            target: 'active',
            conversations: 10,
            platform_cases: 6,
            license_cases: 10,
            tokens: 0,
            uses_token_budget: false,
            allowed: true,
            reason: null,
            batch_size: 50,
          }),
      },
    });
    renderApp('/optimization?section=evaluation');
    expect(
      await screen.findByText('Platform 6 · License 10 · Shared cases run once'),
    ).toBeInTheDocument();
    const platform = screen.getByRole('button', { name: /Platform\s*6 cases/ });
    expect(
      await screen.findByText('Active · 4 additional License cases evaluated separately'),
    ).toBeInTheDocument();
    const license = screen.getByRole('button', { name: /License\s*10 cases/ });
    expect(platform).toHaveAttribute('aria-pressed', 'true');
    expect(within(platform).getByText('83.3%')).toBeInTheDocument();
    expect(within(license).getByText('80%')).toBeInTheDocument();
    expect(within(license).getByText('0.6667')).toBeInTheDocument();
    expect(
      screen.getByText(/10 License cases.*stratified 5-fold.*3,846.*0.9150.*gap alone/),
    ).toBeInTheDocument();
    await userEvent.click(license);
    expect(license).toHaveAttribute('aria-pressed', 'true');
    const matrix = screen.getByRole('table', {
      name: 'License cases by expected and predicted category',
    });
    expect(within(matrix).getAllByRole('rowheader')).toHaveLength(5);
    expect(
      within(matrix).getByRole('columnheader', { name: 'Activation failure' }),
    ).toBeInTheDocument();
    expect(within(matrix).getByText('5')).toBeInTheDocument();
    expect(screen.getByText(/Added 4 cases.*reused 6 predictions/)).toBeInTheDocument();
    await userEvent.click(platform);
    expect(
      screen.getByRole('table', { name: 'Evaluation cases by expected and predicted category' }),
    ).toBeInTheDocument();
    expect(bodies(fetchMock, '/api/evaluations')).toEqual([]);
  });

  it('opens the License matrix directly when only local License cases are available', async () => {
    api({
      compare: comparison({
        candidate: null,
        proposed: null,
        gate: null,
        baseline: evalRun({
          case_count: 0,
          confusion: {},
          macro_f1: null,
          license_report: { ...licenseReport, shared_count: 0, supplemented: false },
        }),
      }),
      routes: {
        '/api/evaluations/estimate': () =>
          jsonResponse({
            target: 'active',
            conversations: 10,
            platform_cases: 0,
            license_cases: 10,
            tokens: 0,
            uses_token_budget: false,
            allowed: true,
            reason: null,
            batch_size: 50,
          }),
      },
    });
    renderApp('/optimization?section=evaluation');
    expect(
      await screen.findByText('10 evaluation cases · local classification only'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /License\s*10 cases/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByRole('table', { name: /License cases by/ })).toBeInTheDocument();
  });

  it('keeps older runs readable and never substitutes platform labels for missing License scores', async () => {
    api({ compare: comparison({ proposed: evalRun({ license_report: licenseReport }) }) });
    renderApp('/optimization?section=evaluation');
    await userEvent.click(await screen.findByRole('button', { name: /License\s*10 cases/ }));
    await userEvent.click(segment('Active'));
    expect(screen.getByRole('button', { name: /No License scores/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Platform\s*6 cases/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.queryByText(/Added 4 cases/)).not.toBeInTheDocument();
    expect(screen.queryByRole('table', { name: /License cases by/ })).not.toBeInTheDocument();
  });

  it('only shows the historical score beside the configuration using its exact bundle', async () => {
    api({
      compare: comparison({
        baseline: evalRun({ license_report: licenseReport }),
        proposed: evalRun({ id: 82, effective_config_id: 2, license_report: licenseReport }),
        license_reference: { config_ids: [1], count: 123, folds: 5, macro_f1: 0.9375 },
      }),
    });
    renderApp('/optimization?section=evaluation');
    expect(await screen.findByText(/Samples and methods differ/)).toBeInTheDocument();
    expect(screen.queryByText(/0.9375/)).not.toBeInTheDocument();
    await userEvent.click(segment('Active'));
    expect(screen.getByText(/123 cases.*0.9375/)).toBeInTheDocument();
  });

  it('does not claim a trend for different License cohorts or score negatives as four-class F1', async () => {
    api({
      compare: comparison({
        baseline: evalRun({ license_report: licenseReport }),
        proposed: evalRun({
          license_report: {
            ...licenseReport,
            dataset_version: 'b'.repeat(64),
            count: 6,
            license: 0,
            macro_f1: null,
            correct_dispatch: 0,
            missed: 0,
            supplemented: false,
            confusion: { unclassified: { unclassified: 5, trial: 1 } },
          },
        }),
      }),
    });
    renderApp('/optimization?section=evaluation');
    expect(await screen.findByText('Different cases')).toBeInTheDocument();
    const license = screen.getByRole('button', { name: /License\s*6 cases/ });
    expect(within(license).getByText('—')).toBeInTheDocument();
    await userEvent.click(license);
    expect(screen.getByText(/Only negative cases/)).toBeInTheDocument();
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
                uses_token_budget: true,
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
    expect(
      within(dialog).getByText(/accepted suggestions return to the active configuration/),
    ).toBeInTheDocument();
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

  it('identifies server provisioning in the configuration history', async () => {
    const [entry] = configHistory().entries;
    const entries = [
      {
        ...entry!,
        actor_id: null,
        gate_status: null,
        reasons: ['real_summaries'],
        signature: null,
      },
    ];
    api({ routes: { '/api/configs/history': () => jsonResponse(configHistory({ entries })) } });
    renderApp('/optimization?section=evaluation');
    expect(await screen.findByText('Real summaries enabled')).toBeInTheDocument();
    expect(screen.getByText(/^System ·/)).toBeInTheDocument();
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

  it('denies viewers access to this management page', async () => {
    api({ role: 'viewer' });
    renderApp('/optimization');
    expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeInTheDocument();
  });
});

describe('reprocess', () => {
  const routes: Record<string, Route> = {
    '/api/reprocess/estimate': () =>
      jsonResponse({
        conversations: 3,
        tokens: 4500,
        uses_token_budget: true,
        allowed: true,
        reason: null,
        batch_size: 50,
      }),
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
      within(item).getByLabelText('An annotation locks this value. Applying changes will keep it.'),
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
