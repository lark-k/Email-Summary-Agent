import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import type { BusinessLine } from '@/api/annotations';
import type { Bundle, EvaluationDetail, Estimate } from '@/api/modelEvaluations';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { comparison } from '@/test/optimization';
import { renderApp } from '@/test/renderApp';

const path = '/datasets?view=evaluations';
const jobs = '/api/model-evaluations';
const registry = '/api/model-bundles';
const timestamp = '2026-12-23T11:30:00Z';
const dataset = 'd'.repeat(64);

function bundle(line: BusinessLine): Bundle {
  return {
    id: 7,
    business_line: line,
    sha256: 'a'.repeat(64),
    size_bytes: 512,
    trained_at: timestamp,
    training_export_id: 8,
    data_version: 'c'.repeat(64),
    training_verified: true,
  };
}

function estimate(line: BusinessLine): Estimate {
  return {
    total: line === 'platform' ? 521 : 793,
    eligible: line === 'platform' ? 492 : 678,
    exclusions: { missing: line === 'platform' ? 29 : 115 },
    concurrency: 1,
    batch_size: 50,
    dataset_version: dataset,
    classifier_configured: true,
  };
}

function run(line: BusinessLine, fields: Partial<EvaluationDetail> = {}): EvaluationDetail {
  return {
    ...estimate(line),
    id: 17,
    bundle: bundle(line),
    attempt: 1,
    created_at: timestamp,
    finished_at: null,
    status: 'running',
    reason: null,
    completed: 23,
    percentage: 4.67,
    current_batch: 1,
    total_batches: line === 'platform' ? 10 : 14,
    batches: [{ number: 1, total: 50, completed: 23, failed: 0 }],
    report: null,
    ...fields,
  };
}

interface Setup {
  routes?: Parameters<typeof mockFetch>[0];
  role?: string;
  job?: EvaluationDetail;
  registered?: boolean;
  hasExports?: boolean;
  preview?: Partial<Estimate>;
}

function setup({
  role = 'admin',
  job,
  registered = true,
  hasExports = true,
  preview,
  routes,
}: Setup = {}) {
  const page = (items: unknown[]) =>
    jsonResponse({ items, total: items.length, page_size: 30, page: 1 });
  const workflow = (url: URL) =>
    url.searchParams.get('business_line') === 'license' ? 'license' : 'platform';
  const start = vi.fn((init: RequestInit) => {
    const { business_line, ...fields } = JSON.parse(String(init.body));
    job = run(business_line, fields);
    return jsonResponse(job, 202);
  });
  const register = vi.fn((url: URL, _init: RequestInit) => {
    registered = true;
    return jsonResponse(bundle(workflow(url)), 201);
  });
  const resume = vi.fn((_: URL, init: RequestInit) => {
    job = run('license', { ...job, status: 'running', attempt: 2, reason: null });
    return jsonResponse(job, init.method === 'POST' ? 202 : 405);
  });
  const cancel = vi.fn(() => {
    job = run('license', { ...job, status: 'cancelled' });
    return jsonResponse(job);
  });
  const fetchMock = mockFetch({
    '/api/me': () =>
      jsonResponse({ id: 2, name: 'Ada', email: 'ada@example.com', role, language: 'en' }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/datasets/summary': () =>
      jsonResponse({
        categories: [
          {
            category: 'demo',
            name: 'Demo',
            train: 0,
            eval: 30,
            eval_with_text: 28,
            pending: 0,
            isolated: 0,
          },
        ],
      }),
    '/api/datasets/threads': () => page([]),
    '/api/datasets/training-exports': (url) =>
      hasExports
        ? page([
            {
              id: 8,
              business_line: workflow(url),
              created_at: timestamp,
              included: 156,
              data_version: 'c'.repeat(64),
            },
          ])
        : page([]),
    [registry]: (url, init) =>
      init.method === 'POST'
        ? register(url, init)
        : page(registered ? [bundle(workflow(url))] : []),
    [jobs + '/estimate']: (url) => jsonResponse({ ...estimate(workflow(url)), ...preview }),
    [jobs]: (url, init) =>
      init.method === 'POST'
        ? start(init)
        : page(job && job.bundle.business_line === workflow(url) ? [job] : []),
    [jobs + '/17']: () => jsonResponse(job),
    [jobs + '/17/resume']: resume,
    [jobs + '/17/cancel']: cancel,
    [jobs + '/versions']: () => jsonResponse([]),
    '/api/model-deployments': () => jsonResponse(activeDeployment()),
    ...routes,
  });
  return { user: userEvent.setup(), fetchMock, start, register, cancel, resume };
}

function activeDeployment() {
  const flow = (digest: string) => ({
    models: [{ provider: 'f94', version: digest.repeat(64), languages: ['zh', 'en'], prompt: '' }],
    thresholds: {},
    review: [],
    strategy: 'single',
  });
  return {
    active: {
      id: 1,
      content_hash: '3'.repeat(64),
      workflows: {
        platform: { ...flow('1'), fit_threshold: 0.7, sample_rate: 0.05 },
        license: { ...flow('2'), renewal_cut: -0.5, specialist_cut: 0 },
      },
    },
    candidate: null,
    previous: null,
    candidate_line: null,
    previous_line: null,
    bundles: [],
    baselines: {},
  };
}

describe('independent model evaluation', () => {
  it('registers the selected file and training batch without JSON encoding the model', async () => {
    const { user, register } = setup({ registered: false });
    renderApp(path);
    const picker = await screen.findByLabelText('Choose .npz file');
    fireEvent.change(picker, { target: { files: [new File(['bad'], 'bundle.json')] } });
    expect(await screen.findByText(/Choose a nonempty/)).toBeInTheDocument();
    const file = new File(['fitted'], 'params.npz', { lastModified: Date.parse(timestamp) });
    fireEvent.change(picker, { target: { files: [file] } });
    const submit = screen.getByRole('button', { name: 'Register bundle' });
    expect(submit).toBeDisabled();
    await user.click(screen.getByRole('combobox', { name: 'Training export' }));
    await user.click(await screen.findByTitle(/^#8 · /));
    await user.click(submit);
    expect(await screen.findByText('Registered bundle #7')).toBeInTheDocument();
    expect(await screen.findByText('Training file verified')).toBeInTheDocument();
    const [url, init] = register.mock.calls[0]!;
    expect(Object.fromEntries(url.searchParams)).toEqual({
      business_line: 'platform',
      training_export_id: '8',
      trained_at: '2026-12-23T11:30:00.000Z',
    });
    expect(init.body).toBe(file);
    expect(new Headers(init.headers).get('Content-Type')).toBe('application/octet-stream');
  });

  it('links to the correct workflow when the first export is still missing', async () => {
    setup({ registered: false, hasExports: false });
    renderApp(path + '&business_line=license');
    expect(await screen.findByText(/Export a training set for this workflow/)).toBeInTheDocument();
    const link = screen.getByRole('link', { name: 'Training exports' });
    expect(link.getAttribute('href')).toContain('business_line=license');
    expect(link.getAttribute('href')).toContain('view=exports');
    expect(screen.getByRole('heading', { name: 'Evaluation set by category' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Register bundle' })).not.toBeInTheDocument();
  });

  it('retains the chosen file and shows the export mismatch only once', async () => {
    const { user, register } = setup({ registered: false });
    register.mockReturnValueOnce(
      jsonResponse(
        {
          error: {
            code: 'validation_failed',
            details: [{ field: 'training_export_id', code: 'bundle_data_mismatch' }],
          },
        },
        422,
      ),
    );
    renderApp(path);
    const picker = await screen.findByLabelText('Choose .npz file');
    fireEvent.change(picker, { target: { files: [new File(['fitted'], 'chosen.npz')] } });
    await user.click(screen.getByRole('combobox', { name: 'Training export' }));
    await user.click(await screen.findByTitle(/^#8 · /));
    await user.click(screen.getByRole('button', { name: 'Register bundle' }));
    expect(await screen.findAllByText(/The training file hash does not match/)).toHaveLength(1);
    expect(screen.getByRole('button', { name: 'chosen.npz' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Start evaluation' })).not.toBeInTheDocument();
  });

  it('changes populations by workflow and pins the selected version and limits on start', async () => {
    const { user, start } = setup();
    const { router } = renderApp(path);
    expect(await screen.findByText('10 batches · 42 in the last batch')).toBeInTheDocument();
    await user.click(screen.getByText('License'));
    expect(await screen.findByText('14 batches · 28 in the last batch')).toBeInTheDocument();
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Batch size' }), {
      target: { value: '113' },
    });
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Concurrency' }), {
      target: { value: '2' },
    });
    expect(await screen.findByText('6 batches · 113 in the last batch')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Start evaluation' }));
    expect(await screen.findByRole('heading', { name: 'Run #17' })).toBeInTheDocument();
    expect(JSON.parse(String(start.mock.calls[0]![0].body))).toEqual({
      business_line: 'license',
      bundle_id: 7,
      dataset_version: dataset,
      concurrency: 2,
      batch_size: 113,
    });
    expect(router.state.location.search).toContain('job_id=17');
    expect(screen.queryByText('Evaluation report')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Running' })).toBeDisabled();
    expect(screen.getByRole('spinbutton', { name: 'Batch size' })).toBeDisabled();
    expect(screen.getByRole('spinbutton', { name: 'Concurrency' })).toBeDisabled();
  });

  it('previews the selected historical dataset and sends its immutable source on start', async () => {
    const old = 'e'.repeat(64);
    const { user, start } = setup({
      routes: {
        [jobs + '/versions']: () =>
          jsonResponse([
            { id: 11, bundle: bundle('platform'), dataset_version: old, eligible: 88 },
          ]),
        [jobs + '/estimate']: (url) =>
          jsonResponse(
            url.searchParams.get('source_id') === '11'
              ? {
                  ...estimate('platform'),
                  total: 88,
                  eligible: 88,
                  exclusions: {},
                  dataset_version: old,
                }
              : estimate('platform'),
          ),
      },
    });
    renderApp(path);
    await user.click(await screen.findByRole('combobox', { name: 'Evaluation set' }));
    await user.click(await screen.findByTitle(old));
    expect(await screen.findByText(/Uses the frozen conversations/)).toBeInTheDocument();
    expect(screen.getByText('2 batches · 38 in the last batch')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Start evaluation' }));
    await waitFor(() => expect(start).toHaveBeenCalledOnce());
    expect(JSON.parse(String(start.mock.calls[0]![0].body))).toMatchObject({
      source_id: 11,
      dataset_version: old,
      bundle_id: 7,
    });
  });

  it('restores pinned progress on reload and retries only the original job', async () => {
    const job = run('license', {
      status: 'failed',
      reason: 'wrong_model',
      batch_size: 113,
      concurrency: 2,
      completed: 260,
      current_batch: 3,
      total_batches: 6,
      percentage: 38.35,
      batches: [{ number: 3, completed: 34, total: 113, failed: 1 }],
    });
    const { user, start, resume, cancel } = setup({
      job,
      preview: { dataset_version: 'b'.repeat(64) },
    });
    renderApp(path + '&business_line=license&job_id=17');
    expect(
      await screen.findByText(/The classifier returned a different model version/),
    ).toBeInTheDocument();
    expect(screen.getByText('Different evaluation set')).toBeInTheDocument();
    expect(screen.getByRole('spinbutton', { name: 'Batch size' })).toHaveValue('113');
    expect(screen.getByRole('spinbutton', { name: 'Concurrency' })).toHaveValue('2');
    expect(screen.getByText('260 / 678')).toBeInTheDocument();
    expect(screen.getByText('Batch 3 of 6')).toBeInTheDocument();
    expect(screen.queryByText('Download report')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Retry unfinished cases' }));
    expect(await screen.findByRole('button', { name: 'Cancel run' })).toBeInTheDocument();
    expect(resume).toHaveBeenCalledOnce();
    expect(resume.mock.calls[0]![1].body).toBeUndefined();
    await user.click(screen.getByRole('button', { name: 'Cancel run' }));
    await screen.findByText(/You can resume later/);
    await user.click(screen.getAllByRole('button', { name: 'Cancel run' }).at(-1)!);
    expect(await screen.findByRole('button', { name: 'Resume run' })).toBeInTheDocument();
    expect(cancel).toHaveBeenCalledOnce();
    expect(start).not.toHaveBeenCalled();
    expect(screen.queryByRole('heading', { name: 'Evaluation report' })).not.toBeInTheDocument();
  });

  function completedPlatform() {
    const snapshot = (f1: number) => {
      const perClass = {
        demo: { support: 492, predicted: 492, correct: 246, precision: 0.5, recall: 0.5, f1 },
      };
      return {
        automatic: 492,
        correct: 246,
        business_coverage: 1,
        confusion: { demo: { demo: 246, unclassified: 246 } },
        full_confusion: { demo: { demo: 246, unclassified: 246 } },
        per_class: perClass,
        automatic_per_class: perClass,
        full_per_class: perClass,
      };
    };
    return run('platform', {
      status: 'completed',
      scoring_version: 'protocol-1',
      completed: 492,
      current_batch: 10,
      percentage: 100,
      batches: [{ number: 10, total: 42, completed: 42, failed: 0 }],
      report: {
        count: 492,
        business: 492,
        updates: 6,
        first: snapshot(0.25),
        latest: snapshot(0.5),
      },
    });
  }

  it('shows both unregistered live schemes and keeps historical folds separate', async () => {
    const record = { folds: 5, report_sha256: '9'.repeat(64) };
    const scores = {
      count: 3846,
      correct_dispatch: 905,
      wrong_class: 14,
      missed: 65,
      false_dispatch: 77,
      macro_f1: 0.915,
      per_class: {
        trial: { support: 10, predicted: 10, correct: 9, precision: 0.9, recall: 0.9, f1: 0.9 },
      },
    };
    const deployment = {
      ...activeDeployment(),
      baselines: {
        license: {
          ...record,
          method: 'stratified',
          model_sha256: '2'.repeat(64),
          metrics: scores,
          confusion: { trial: { trial: 9 } },
          grouped_comparison: { ...scores, macro_f1: 0.864, confusion: { trial: { trial: 8 } } },
        },
        platform: { ...record, model_sha256: '1'.repeat(63) + '2', metrics: { count: 2466 } },
      },
    };
    const { user, fetchMock } = setup({
      registered: false,
      hasExports: false,
      routes: {
        '/api/model-deployments': () => jsonResponse(deployment),
      },
    });
    renderApp(path);
    expect(await screen.findByText('0.915')).toBeInTheDocument();
    expect(screen.getAllByText('Unregistered · No training export')).toHaveLength(2);
    expect(
      screen.getByText('No historical cross-validation matches this version.'),
    ).toBeInTheDocument();
    expect(screen.queryByText('2,466')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'View License requests details' }));
    const drawer = await screen.findByRole('dialog');
    expect(within(drawer).getByText('2'.repeat(64))).toBeInTheDocument();
    expect(within(drawer).getByText('-0.50')).toBeInTheDocument();
    await user.click(within(drawer).getByText('Grouped folds'));
    expect(within(drawer).getByText('0.864')).toBeInTheDocument();
    await user.click(within(drawer).getByText('Confusion matrix'));
    expect(within(drawer).getByText('8')).toBeInTheDocument();
    expect(within(drawer).queryByRole('link')).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);
  });

  it('filters the exact matrix cell and retains the frozen stage on the detail page', async () => {
    const cases = vi.fn(() =>
      jsonResponse({
        page: 1,
        page_size: 20,
        total: 246,
        items: [
          {
            thread_id: 203,
            position: 1,
            subject: 'Synthetic conversation',
            readable: true,
            expected: 'demo',
            predicted: 'unclassified',
            raw: 'demo',
            correct: false,
            automatic: false,
            scores: { demo: 0.8 },
          },
        ],
      }),
    );
    const { user } = setup({
      job: completedPlatform(),
      routes: { [jobs + '/17/cases']: cases },
    });
    const { router } = renderApp(path);
    await user.click(await screen.findByText('First message'));
    await user.click(screen.getByRole('button', { name: 'Confusion matrix' }));
    await user.click(
      await screen.findByRole('link', { name: /Demo labeled, unclassified predicted/ }),
    );
    expect(await screen.findByText(/Synthetic conversation/)).toBeInTheDocument();
    expect(router.state.location.search).toContain('job_id=17');
    expect(router.state.location.search).toContain('stage=first');
    expect(router.state.location.search).toContain('mode=full');
    expect(router.state.location.search).toContain('expected=demo&predicted=unclassified');
    expect(screen.getByText('80%')).toBeInTheDocument();
    expect(cases).toHaveBeenCalledOnce();
    await user.click(screen.getByRole('button', { name: 'Back to report' }));
    expect(await screen.findByRole('region', { name: 'Confusion matrix' })).toBeInTheDocument();
    expect(router.state.location.search).toContain('stage=first');
  });

  it('limits the trend to the same cohort and scoring protocol, and links each version', async () => {
    const entry = (id: number, score: number) => {
      const stage = {
        business_coverage: score,
        full: { demo: score },
        automatic: { demo: score / 2 },
      };
      return {
        id,
        bundle: { ...bundle('platform'), id },
        eligible: 492,
        dataset_version: dataset,
        scoring_version: 'protocol-1',
        scores: { first: stage, latest: stage },
      };
    };
    const { user } = setup({
      job: completedPlatform(),
      routes: {
        [jobs + '/versions']: () =>
          jsonResponse([
            entry(5, 0.2),
            entry(7, 0.6),
            { ...entry(8, 0.8), dataset_version: 'e'.repeat(64) },
            { ...entry(9, 0.9), scoring_version: 'old' },
          ]),
      },
    });
    renderApp(path + '&job_id=17&tab=comparison');
    const region = await screen.findByRole('region', { name: 'Versions' });
    expect(within(region).getByText('0.200')).toBeInTheDocument();
    expect(within(region).getByText('0.600')).toBeInTheDocument();
    expect(within(region).queryByText('0.800')).not.toBeInTheDocument();
    expect(within(region).queryByText('0.900')).not.toBeInTheDocument();
    await user.click(screen.getByText(/Automatic F1|Auto F1/));
    const link = within(region).getByRole('link', { name: /Demo · #5 · 0.100/ });
    expect(link.getAttribute('href')).toContain('job_id=5');
    expect(link.getAttribute('href')).toContain('mode=automatic');
  });

  it('previews the proposed digest and never posts an activation from a model report', async () => {
    const propose = vi.fn(() => jsonResponse({}, 201));
    const { user, fetchMock } = setup({
      job: completedPlatform(),
      routes: { '/api/model-deployments/candidate': propose },
    });
    renderApp(path);
    await user.click(await screen.findByRole('button', { name: 'Create candidate' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('a'.repeat(64))).toBeInTheDocument();
    expect(propose).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole('button', { name: 'Create candidate' }));
    await waitFor(() => expect(propose).toHaveBeenCalledOnce());
    const request = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/candidate'));
    expect(JSON.parse(String(request?.[1]?.body))).toEqual({
      business_line: 'platform',
      active_id: 1,
      evaluation_id: 17,
    });
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('/activate'))).toBe(false);
  });

  it('keeps the paired run, routing configuration and case list together', async () => {
    const manifest = 'b'.repeat(64);
    const pair = vi.fn((url: URL) =>
      jsonResponse({
        platform_id: 17,
        license_id: Number(url.searchParams.get('license_id')),
        config_id: Number(url.searchParams.get('config_id')),
        manifest,
        exclusions: { unpaired: 2 },
        report: {
          count: 490,
          correct: 481,
          changed: 4,
          improved: 3,
          regressed: 1,
          confusion: { demo: { demo: 481, unclassified: 9 } },
          per_class: {},
        },
      }),
    );
    const { user } = setup({
      job: completedPlatform(),
      routes: {
        [jobs + '/versions']: (url) =>
          jsonResponse(
            url.searchParams.get('business_line') === 'license'
              ? [21, 22].map((id) => ({
                  id,
                  bundle: bundle('license'),
                  dataset_version: dataset,
                  eligible: 678,
                }))
              : [],
          ),
        [jobs + '/17/coordination']: pair,
      },
    });
    renderApp(path + '&job_id=17&tab=joint&partner=21');
    expect(await screen.findByText('490 of 492 platform cases matched')).toBeInTheDocument();
    const cell = await screen.findByRole('link', { name: /Demo labeled, unclassified predicted/ });
    const filters = new URL(cell.getAttribute('href')!, 'http://localhost').searchParams;
    expect(Object.fromEntries(filters)).toMatchObject({
      job_id: '17',
      license_id: '21',
      config_id: '1',
      manifest,
      tab: 'joint',
      expected: 'demo',
      predicted: 'unclassified',
    });
    await user.click(screen.getByRole('combobox', { name: 'Paired evaluation' }));
    await user.click(await screen.findByText(/^Run #22 ·/));
    await waitFor(() =>
      expect(screen.getByRole('link', { name: 'View errors' }).getAttribute('href')).toContain(
        'license_id=22',
      ),
    );
    expect(pair).toHaveBeenCalledTimes(2);
  });

  it('requests a signature and confirmation before activating the reviewed configuration', async () => {
    const state = activeDeployment();
    const results = comparison();
    const activate = vi.fn((_url: URL, _init: RequestInit) =>
      jsonResponse({
        status: 'needs_signature',
        reasons: [],
        active: results.candidate,
      }),
    );
    const { user } = setup({
      job: completedPlatform(),
      routes: {
        '/api/model-deployments': () =>
          jsonResponse({
            ...state,
            active: { ...state.active, ...results.active },
            candidate: { ...state.active, ...results.candidate },
            candidate_line: 'platform',
          }),
        '/api/evaluations/comparison': () => jsonResponse(results),
        '/api/evaluations/estimate': (url) =>
          jsonResponse({
            target: url.searchParams.get('target'),
            allowed: true,
            batch_size: 50,
            conversations: 492,
            tokens: 42,
            uses_token_budget: true,
          }),
        '/api/batch-jobs': () => jsonResponse({ items: [], total: 0, page: 1, page_size: 20 }),
        '/api/categories': () => jsonResponse([]),
        '/api/configs/activate': activate,
      },
    });
    renderApp(path);
    await user.click(await screen.findByRole('button', { name: /Review candidate #/ }));
    const button = await screen.findByRole('button', { name: 'Activate candidate' });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Signed reason'), {
      target: { value: 'Reviewed by hand' },
    });
    expect(button).toBeEnabled();
    await user.click(button);
    const confirm = (await screen.findByText(/New mail will use /)).closest(
      '[role="dialog"]',
    ) as HTMLElement;
    expect(activate).not.toHaveBeenCalled();
    await user.click(within(confirm).getByRole('button', { name: 'Activate candidate' }));
    await waitFor(() => expect(activate).toHaveBeenCalledOnce());
    expect(JSON.parse(String(activate.mock.calls[0]![1].body))).toEqual({
      baseline_run_id: 81,
      candidate_run_id: 82,
      signature: 'Reviewed by hand',
    });
  });

  it('confirms rollback with the original hash and checks the active id', async () => {
    const state = activeDeployment();
    const previous = { ...state.active, id: 9, content_hash: 'f'.repeat(64) };
    const rollback = vi.fn((_url: URL, _init: RequestInit) =>
      jsonResponse({ active: previous, unresolved: [] }),
    );
    const { user } = setup({
      routes: {
        '/api/model-deployments': () =>
          jsonResponse({ ...state, previous, previous_line: 'platform' }),
        '/api/configs/rollback': rollback,
      },
    });
    renderApp(path);
    await user.click(await screen.findByRole('button', { name: /Roll back Platform/ }));
    const modal = await screen.findByRole('dialog');
    expect(within(modal).getByText(previous.content_hash)).toBeInTheDocument();
    expect(rollback).not.toHaveBeenCalled();
    await user.click(within(modal).getByText('Confirm rollback'));
    await waitFor(() => expect(rollback).toHaveBeenCalledOnce());
    expect(JSON.parse(String(rollback.mock.calls[0]![1].body))).toEqual({
      active_id: 1,
      effective_config_id: 9,
    });
  });

  it('can inspect a completed platform run by stage and expand its batches', async () => {
    const { user } = setup({ job: completedPlatform() });
    const { router } = renderApp(path);
    expect(await screen.findByRole('heading', { name: 'Evaluation report' })).toBeInTheDocument();
    expect(screen.getAllByText('0.500')).toHaveLength(2);
    await user.click(screen.getByText('First message'));
    expect(screen.getAllByText('0.250')).toHaveLength(2);
    await user.click(screen.getByRole('button', { name: 'Batch details' }));
    expect(screen.getByText('42 / 42')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Run history' }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: /Run #17/ }));
    await waitFor(() => expect(router.state.location.search).toContain('job_id=17'));
  });

  it('keeps the negative class visible alongside the four-intent License score', async () => {
    setup({
      job: run('license', {
        status: 'completed',
        completed: 678,
        current_batch: 14,
        percentage: 100,
        report: {
          count: 678,
          license: 138,
          correct_dispatch: 120,
          missed: 12,
          wrong_class: 6,
          false_dispatch: 8,
          macro_f1: 0.789,
          per_class: {
            unclassified: {
              support: 540,
              predicted: 544,
              correct: 532,
              precision: 0.98,
              recall: 0.985,
              f1: 0.982,
            },
          },
        },
      }),
    });
    renderApp(path + '&business_line=license');
    expect(await screen.findByText('Macro F1 · 4 intents')).toBeInTheDocument();
    expect(screen.getByText('0.789')).toBeInTheDocument();
    expect(screen.getByText('False dispatch')).toBeInTheDocument();
    expect(screen.getByText('0.982')).toBeInTheDocument();
    expect(screen.queryByText('First message')).not.toBeInTheDocument();
  });

  it('blocks empty evaluation sets and explains the exclusions', async () => {
    setup({ preview: { eligible: 0, exclusions: { missing: 521 } } });
    renderApp(path);
    expect(await screen.findByText(/No eligible conversations/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Start evaluation' })).toBeDisabled();
  });

  it('never presents a selected run under a different workflow', async () => {
    setup({ job: run('license', { status: 'interrupted', reason: 'process_interrupted' }) });
    renderApp(path + '&business_line=platform&job_id=17');
    expect(await screen.findByText(/The bundle does not match this workflow/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View latest run' })).toHaveAttribute(
      'href',
      path + '&business_line=platform',
    );
    expect(screen.queryByText('Run #17')).not.toBeInTheDocument();
    expect(screen.queryByText('Resume run')).not.toBeInTheDocument();
  });

  it('defaults to the reported model and marks a different selection without relabeling the run', async () => {
    const previous = { ...bundle('platform'), id: 6, sha256: 'e'.repeat(64) };
    const { user } = setup({ job: { ...completedPlatform(), bundle: previous } });
    renderApp(path);
    expect(await screen.findByText(/Model version #6/)).toBeInTheDocument();
    expect(screen.getByText(/^#6 · e+/)).toBeInTheDocument();
    await user.click(screen.getByRole('combobox', { name: 'Model version' }));
    await user.click(await screen.findByTitle('a'.repeat(64)));
    expect(await screen.findByText('Different from the selected bundle')).toBeInTheDocument();
    expect(screen.getByText(/Model version #6/)).toBeInTheDocument();
  });

  it('shows setup instructions when the classifier is disabled', async () => {
    setup({ preview: { classifier_configured: false } });
    renderApp(path);
    expect(await screen.findByText(/Enable the local classifier/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Start evaluation' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Register bundle' })).not.toBeInTheDocument();
  });

  it('does not fetch global evaluation data for annotators', async () => {
    const { fetchMock } = setup({ role: 'annotator' });
    renderApp(path + '&job_id=17');
    await screen.findByRole('button', { name: 'Category stats' });
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/api/model-'))).toBe(false);
  });
});
