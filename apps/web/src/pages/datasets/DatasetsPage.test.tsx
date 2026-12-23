import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { CategoryStats, DatasetDetail } from '@/api/datasets';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { renderApp } from '@/test/renderApp';

import { datasetUrl, readFilters } from './datasetState';

const demo: CategoryStats = {
  category: 'demo',
  name: 'Demo',
  name_zh: '演示',
  train: 30,
  train_with_text: 28,
  eval: 10,
  eval_with_text: 8,
  train_units: 4,
  train_minimum: 5,
  train_gap: 1,
  eval_gap: 12,
  isolated: 3,
  pending: 5,
};

const item: DatasetDetail = {
  thread_id: 57,
  subject: 'Demo for our team',
  last_at: '2026-12-10T05:42:00Z',
  category: 'demo',
  platform_name: 'Demo',
  platform_name_zh: '演示',
  review_status: 'reviewed',
  dataset: 'train',
  availability: 'available',
  membership: 'train',
  source: 'import',
  sources: [{ file: 'source.xlsx', row: 7 }],
  author: 'River',
  reason: 'Direct request',
  reviewed_by: 'Other',
  reviewed_at: null,
  confirmed_at: null,
  group_id: 28,
  fold: null,
  messages: [
    {
      id: 1,
      internal_date: '2026-12-10T05:42:00Z',
      sender_kind: 'customer',
      cleaned_body: 'Please arrange a demo',
      expired: false,
    },
    {
      id: 2,
      internal_date: '2026-12-11T05:42:00Z',
      sender_kind: 'internal',
      cleaned_body: null,
      expired: true,
    },
  ],
};

function setup(role = 'admin') {
  const requests: URL[] = [];
  const empty = { items: [], page: 1, page_size: 8, total: 0 };
  const fetchMock = mockFetch({
    '/api/me': () =>
      jsonResponse({ id: 3, role, name: 'Ada', email: 'ada@example.com', language: 'en' }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/annotations/threads': () =>
      jsonResponse({
        ...empty,
        result_counts: { unlabeled: 0, platform: 0, license: 0, disputed: 0 },
      }),
    '/api/annotations/pending': () => jsonResponse(empty),
    '/api/datasets/summary': (url) => {
      const line = url.searchParams.get('business_line');
      return jsonResponse({
        business_line: line,
        eval_minimum: 20,
        categories:
          line === 'platform'
            ? [demo]
            : [
                {
                  ...demo,
                  category: 'unclassified',
                  train_minimum: 3,
                  train_units: 2,
                  isolated: 0,
                },
              ],
      });
    },
    '/api/datasets/threads': (url) => {
      requests.push(url);
      const p = url.searchParams;
      const dataset = p.get('dataset');
      const license = p.get('business_line') === 'license';
      return jsonResponse({
        items:
          p.get('q') === 'absent'
            ? []
            : [{ ...item, dataset, category: license ? 'unclassified' : 'demo' }],
        page: Number(p.get('page') ?? 1),
        page_size: 20,
        total: p.get('q') === 'absent' ? 0 : dataset === 'train' ? 30 : 8,
      });
    },
    '/api/datasets/threads/57': () =>
      jsonResponse(
        role === 'admin'
          ? item
          : { ...item, author: null, reason: null, sources: [], reviewed_by: null },
      ),
  });
  return { fetchMock, requests, user: userEvent.setup() };
}

describe('training and evaluation conversations', () => {
  it('switches between usable inputs and the full dataset without losing the selected category', async () => {
    const { user, requests } = setup();
    renderApp('/datasets?category=demo');
    const tabs = within(await screen.findByRole('navigation', { name: 'Dataset' }));
    await user.click(await tabs.findByRole('link', { name: 'Evaluation · 8 usable' }));
    await waitFor(() => expect(requests.at(-1)?.searchParams.get('usable')).toBe('true'));
    expect(requests.at(-1)?.searchParams.get('category')).toBe('demo');
    await user.click(tabs.getByRole('link', { name: 'Evaluation 10' }));
    await waitFor(() =>
      expect(Object.fromEntries(requests.at(-1)!.searchParams)).toEqual({
        business_line: 'platform',
        dataset: 'eval',
        category: 'demo',
        page_size: '20',
      }),
    );
    await user.click(screen.getByText('License'));
    await waitFor(() => expect(requests.at(-1)?.searchParams.get('business_line')).toBe('license'));
    expect(requests.at(-1)?.searchParams.has('category')).toBe(false);
    expect(tabs.queryByText('Isolated')).not.toBeInTheDocument();
  });

  it('opens from manual labeling with the category and ignores pending and isolated in the ratio', async () => {
    const { user, requests } = setup();
    const { router } = renderApp('/annotations');
    await user.click(await screen.findByRole('button', { name: 'Training & evaluation stats' }));
    const dialog = within(await screen.findByRole('dialog'));
    const train = await dialog.findByRole('link', { name: 'Demo · Training · 30' });
    expect(dialog.getByRole('link', { name: 'Demo · Evaluation · 25%' })).toHaveAttribute(
      'href',
      '/datasets?business_line=platform&dataset=eval&category=demo',
    );
    expect(dialog.getByRole('link', { name: 'Demo · Isolated · 3' })).toHaveAttribute(
      'href',
      expect.stringContaining('dataset=isolated'),
    );
    expect(dialog.getByText('Training groups needed · 1')).toBeVisible();
    expect(dialog.getByText('Eval cases needed · 12')).toBeVisible();
    await user.click(train);
    await screen.findByRole('link', { name: /Demo for our team/ });
    expect(router.state.location.pathname).toBe('/datasets');
    expect(Object.fromEntries(requests.at(-1)!.searchParams)).toMatchObject({
      business_line: 'platform',
      dataset: 'train',
      category: 'demo',
    });
  });

  it('drills from optimization into usable License negatives by class, or follows the share for all cases', async () => {
    const { user, requests } = setup();
    renderApp('/optimization');
    await user.click(await screen.findByRole('button', { name: 'Training & evaluation stats' }));
    const dialog = within(await screen.findByRole('dialog'));
    await user.click(await dialog.findByText('License'));
    const available = await dialog.findByRole('link', {
      name: 'Unclassified · Evaluation · Usable text · 8',
    });
    expect(dialog.getByRole('link', { name: 'Unclassified · Evaluation · 25%' })).toHaveAttribute(
      'href',
      '/datasets?business_line=license&dataset=eval&category=unclassified',
    );
    expect(dialog.queryByText('Isolated')).not.toBeInTheDocument();
    await user.click(available);
    expect(await screen.findByText('License · Unclassified negative')).toBeVisible();
    expect(screen.getByText('Platform · Demo')).toBeVisible();
    expect(Object.fromEntries(requests.at(-1)!.searchParams)).toMatchObject({
      business_line: 'license',
      dataset: 'eval',
      category: 'unclassified',
      usable: 'true',
    });
  });

  it('keeps the second page, review, text and search filters after opening and closing the read-only detail', async () => {
    const { user, requests, fetchMock } = setup();
    const path =
      '/datasets?business_line=platform&dataset=train&category=demo&review_status=reviewed&usable=true&q=Demo&page=2';
    const { router } = renderApp(path);
    await user.click(await screen.findByRole('link', { name: /Demo for our team/ }));
    const details = within(await screen.findByRole('dialog'));
    expect(await details.findByText('Please arrange a demo')).toBeVisible();
    expect(details.getByText(/retention period/)).toBeVisible();
    expect(details.getByText(/source.xlsx/)).toBeVisible();
    expect(details.getByText(/Direct request/)).toBeVisible();
    expect(details.getByText('#28')).toBeVisible();
    expect(details.getByRole('link', { name: /Open original/ })).toHaveAttribute(
      'href',
      '/threads/57',
    );
    await user.keyboard('{Escape}');
    await waitFor(() =>
      expect(router.state.location.pathname + router.state.location.search).toBe(path),
    );
    expect(requests[0]?.searchParams.get('review_status')).toBe('reviewed');
    expect(requests[0]?.searchParams.get('page')).toBe('2');
    expect(fetchMock.mock.calls.every(([, init]) => !init?.method || init.method === 'GET')).toBe(
      true,
    );
  });

  it('permits the assigned view without offering a link to the original or exposing attribution', async () => {
    const { user } = setup('annotator');
    renderApp('/datasets');
    expect(await screen.findByRole('link', { name: 'Training & evaluation' })).toBeInTheDocument();
    await user.click(await screen.findByRole('link', { name: /Demo for our team/ }));
    const dialog = within(await screen.findByRole('dialog'));
    await dialog.findByText('Please arrange a demo');
    expect(dialog.queryByRole('link')).not.toBeInTheDocument();
    expect(dialog.queryByText(/River|source.xlsx|Direct request/)).not.toBeInTheDocument();
  });

  it('denies a viewer before making a dataset request', async () => {
    const { fetchMock } = setup('viewer');
    renderApp('/datasets');
    await screen.findByText('Ada');
    expect(screen.queryByRole('link', { name: 'Training & evaluation' })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/api/datasets'))).toBe(false);
  });

  it('resets paging on search and clears the empty state without changing workflows', async () => {
    const { user, requests } = setup();
    renderApp('/datasets?business_line=license&dataset=train&page=2');
    const field = await screen.findByPlaceholderText('Subject or ID');
    await user.type(field, 'absent{Enter}');
    await user.click(await screen.findByRole('button', { name: 'Clear filters' }));
    await screen.findByText('License · Unclassified negative');
    expect(requests.at(-2)?.searchParams.get('q')).toBe('absent');
    expect(requests.at(-2)?.searchParams.has('page')).toBe(false);
    expect(Object.fromEntries(requests.at(-1)!.searchParams)).toEqual({
      business_line: 'license',
      dataset: 'train',
      page_size: '20',
    });
  });

  it('preserves evaluation task filters only in an evaluation context', () => {
    const params = new URLSearchParams(
      'business_line=license&dataset=eval&run_id=33&expected=activation&predicted=reset&result=false_dispatch',
    );
    const filters = readFilters(params);
    expect(datasetUrl(filters)).toContain(
      'run_id=33&result=false_dispatch&expected=activation&predicted=reset',
    );
    params.set('dataset', 'isolated');
    expect(readFilters(params)).toEqual({ business_line: 'license', dataset: 'train' });
  });
});
