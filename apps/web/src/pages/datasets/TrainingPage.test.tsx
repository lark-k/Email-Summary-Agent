import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import type { ExportBatch, TrainingRow } from '@/api/trainingExports';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { renderApp } from '@/test/renderApp';

import { readTraining } from './trainingState';

const batch: ExportBatch = {
  id: 7,
  business_line: 'platform',
  created_at: '2026-12-23T11:11:11Z',
  created_by_id: 42,
  data_version: '4'.repeat(64),
  included: 2,
  priority: 1,
  excluded: 1,
};
const row: TrainingRow = {
  thread_id: 46,
  subject: 'Book a walkthrough',
  category: 'demo',
  subtype: 'Demo',
  platform_name_zh: '演示',
  dataset: 'train',
  group_id: 72,
  fold: 3,
  prediction_id: 44,
  predicted_category: 'inquiry',
  model_version: 'model-2',
  prediction_source: 'live',
  predicted_at: batch.created_at,
  disagrees: true,
  reason: null,
  position: null,
};
const root = '/api/datasets/training-exports';

function setup({ role = 'admin', compared = 6, eligible = 2, labeled = 0 } = {}) {
  const page = { page: 1, page_size: 20, total: 1, items: [row] };
  const requests: URL[] = [];
  const submit = vi.fn((_: URL, init: RequestInit) => {
    if (init.method !== 'POST') return jsonResponse({ ...page, items: [batch] });
    return new Response('{"key":"46"}\n', {
      headers: {
        'Content-Disposition': 'attachment; filename="platform-train-7-test.jsonl"',
        'X-Training-Export-Id': '7',
        'Content-Type': 'application/x-ndjson',
      },
    });
  });
  const fetchMock = mockFetch({
    '/api/me': () =>
      jsonResponse({ id: 3, role, name: 'Ada', email: 'ada@example.com', language: 'en' }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/datasets/summary': () =>
      jsonResponse({
        categories: [
          { category: 'demo', name: 'Demo', train: labeled, eval: 0, pending: 0, isolated: 0 },
          { category: 'inquiry', name: 'Inquiry' },
        ],
      }),
    '/api/datasets/threads': () => jsonResponse({ ...page, total: 0, items: [] }),
    '/api/datasets/disagreements': (url) => {
      requests.push(url);
      const license = url.searchParams.get('business_line') === 'license';
      const version = url.searchParams.get('model_version');
      return jsonResponse({
        ...page,
        compared,
        mismatches: compared ? 1 : 0,
        versions: ['model-2', 'model-1'],
        total: compared ? 1 : 0,
        items: compared
          ? [
              license
                ? { ...row, category: 'unclassified', predicted_category: 'renew' }
                : { ...row, model_version: version || 'model-2' },
            ]
          : [],
      });
    },
    [root]: submit,
    [`${root}/rows`]: (url) => {
      requests.push(url);
      const archived = url.searchParams.has('batch_id');
      const excluded = url.searchParams.get('outcome') === 'excluded' || !eligible;
      return jsonResponse({
        ...page,
        included: eligible,
        priority: eligible ? 1 : 0,
        reasons: { eval: 1 },
        batch: archived ? batch : null,
        items: [
          excluded
            ? { ...row, thread_id: 55, subject: 'Reserved', dataset: 'eval', reason: 'eval' }
            : { ...row, position: archived ? 1 : null },
        ],
      });
    },
    [`${root}/7/file`]: () =>
      jsonResponse(
        { error: { code: 'conflict', details: [{ code: 'training_data_changed' }] } },
        409,
      ),
  });
  return { fetchMock, requests, submit, user: userEvent.setup() };
}

describe('training exports and disagreement review', () => {
  it('distinguishes missing predictions from agreement', async () => {
    setup({ compared: 0 });
    renderApp('/datasets?view=disagreements');
    expect(await screen.findByText(/No comparisons yet/)).toBeInTheDocument();
    expect(screen.queryByText(/All comparable predictions agree/)).not.toBeInTheDocument();
  });

  it('offers labeled conversations separately when there are no predictions to compare', async () => {
    const { user } = setup({ compared: 0, labeled: 4 });
    const { router } = renderApp('/datasets?view=disagreements');
    expect(
      await screen.findByText(/4 labeled conversations have no recorded prediction/),
    ).toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: 'Model version' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: 'Demo · Training · 4' }));
    expect(Object.fromEntries(new URLSearchParams(router.state.location.search))).toEqual({
      business_line: 'platform',
      category: 'demo',
      dataset: 'train',
    });
  });

  it('keeps the clear action instead of showing unrelated categories for an empty search', async () => {
    setup({ compared: 0, labeled: 4 });
    renderApp('/datasets?view=disagreements&q=unknown');
    await screen.findByRole('combobox', { name: 'Model version' });
    expect(await screen.findByRole('button', { name: 'Clear filters' })).toBeInTheDocument();
    expect(screen.queryByText(/4 labeled conversations/)).not.toBeInTheDocument();
  });

  it('opens from the existing list, filters by model version and clears version on workflow switch', async () => {
    const { user, requests } = setup();
    renderApp('/datasets');
    await user.click(await screen.findByRole('button', { name: 'Model disagreements' }));
    await screen.findByText('Book a walkthrough');
    await user.click(await screen.findByRole('combobox', { name: 'Model version' }));
    await user.click(await screen.findByTitle('model-1'));
    await waitFor(() => expect(requests.at(-1)?.searchParams.get('model_version')).toBe('model-1'));
    await user.click(screen.getByText('License'));
    await screen.findByText('Platform · Demo');
    expect(screen.getByText('License · Unclassified negative')).toBeInTheDocument();
    expect(Object.fromEntries(requests.at(-1)!.searchParams)).toEqual({
      business_line: 'license',
      page_size: '20',
    });
  });

  it('keeps the selected workflow when opening exports immediately after switching', async () => {
    const { requests } = setup();
    const { router } = renderApp('/datasets?view=disagreements&business_line=platform');
    await screen.findByText('Book a walkthrough');
    const line = screen.getByRole('radio', { name: 'License' });
    const shortcut = screen.getByRole('button', { name: 'Training exports' });
    act(() => {
      fireEvent.click(line);
      fireEvent.click(shortcut);
    });
    await screen.findByRole('button', { name: 'Export JSONL' });
    expect(new URLSearchParams(router.state.location.search).get('business_line')).toBe('license');
    await waitFor(() =>
      expect(
        requests.find((url) => url.pathname === root + '/rows')?.searchParams.get('business_line'),
      ).toBe('license'),
    );
  });

  it('checks exclusion reasons and exports the entire workflow only after confirmation', async () => {
    const { user, submit } = setup();
    const { router } = renderApp('/datasets?view=exports&category=demo');
    await user.click(await screen.findByRole('link', { name: 'Excluded 1' }));
    await screen.findByText('Evaluation group');
    await user.click(screen.getByRole('button', { name: 'Export JSONL' }));
    const dialog = within(await screen.findByRole('dialog'));
    expect(dialog.getByText(/Export all 2 eligible/)).toBeInTheDocument();
    expect(submit).not.toHaveBeenCalled();
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    const create = vi.fn(() => 'blob:training');
    const OriginalURL = URL;
    vi.stubGlobal(
      'URL',
      class extends OriginalURL {
        static createObjectURL = create;
        static revokeObjectURL = vi.fn();
      },
    );
    try {
      await user.click(dialog.getByRole('button', { name: 'Confirm and download' }));
      await screen.findByText('File line 1');
      expect(submit).toHaveBeenCalledOnce();
      expect(submit.mock.calls[0]?.[1].body).toBe('{"business_line":"platform"}');
      expect(click).toHaveBeenCalledOnce();
      expect(create).toHaveBeenCalledOnce();
      expect(router.state.location.search).toContain('batch_id=7');
      expect(router.state.location.search).not.toContain('category=');
      expect(screen.getByRole('button', { name: 'Manifest' })).toBeInTheDocument();
    } finally {
      click.mockRestore();
    }
  });

  it('opens a prior batch and reports a change instead of downloading a different dataset', async () => {
    const { user } = setup();
    renderApp('/datasets?view=exports');
    await user.click(await screen.findByRole('button', { name: 'Export history' }));
    const dialog = within(await screen.findByRole('dialog'));
    await user.click(await dialog.findByRole('button', { name: /Export #7/ }));
    await screen.findByText('File line 1');
    expect(screen.getByText(/An export confirms file inclusion only/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Download again' }));
    await waitFor(() => expect(screen.getByText(/inputs or permissions changed/)).toBeVisible());
  });

  it('does not allow empty exports', async () => {
    setup({ eligible: 0 });
    renderApp('/datasets?view=exports');
    await screen.findByText(/No eligible conversations/);
    expect(screen.getByRole('button', { name: 'Export JSONL' })).toBeDisabled();
  });

  it('does not load training controls or global results for assigned annotators', async () => {
    const { fetchMock } = setup({ role: 'annotator' });
    renderApp('/datasets?view=exports&batch_id=7');
    await screen.findByRole('button', { name: 'Category stats' });
    expect(screen.queryByRole('button', { name: 'Training exports' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Model disagreements' })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([path]) => String(path).includes('training-exports'))).toBe(
      false,
    );
  });

  it('keeps historical and version filters separate', () => {
    const query = new URLSearchParams(
      'business_line=license&reason=expired&batch_id=5&model_version=test&predicted=reset',
    );
    expect(readTraining(query, 'exports')).toEqual({
      business_line: 'license',
      view: 'exports',
      batch_id: 5,
      outcome: 'excluded',
      reason: 'expired',
    });
    expect(readTraining(query, 'disagreements')).toEqual({
      business_line: 'license',
      view: 'disagreements',
      model_version: 'test',
      predicted: 'reset',
    });
  });
});
