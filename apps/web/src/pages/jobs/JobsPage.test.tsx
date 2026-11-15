import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import i18n from '@/i18n';
import { jobPage, jobRun } from '@/test/digests';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { renderApp } from '@/test/renderApp';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'viewer', language: 'en' };

type Route = Parameters<typeof mockFetch>[0][string];

function api(jobs: Route = () => jsonResponse(jobPage()), language = 'en') {
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, language }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/jobs': jobs,
  });
}

const requests = (fetchMock: ReturnType<typeof api>) =>
  fetchMock.mock.calls
    .map(([input]) => new URL(String(input), 'http://localhost'))
    .filter((url) => url.pathname === '/api/jobs')
    .map((url) =>
      Object.fromEntries(
        [...new Set(url.searchParams.keys())].map((key) => {
          const values = url.searchParams.getAll(key);
          return [key, values.length > 1 ? values : values[0]!];
        }),
      ),
    );

const row = (text: string) => screen.getByText(text).closest('tr')!;

describe('job log page', () => {
  it('lists runs with their status, duration, counts and errors', async () => {
    const fetchMock = api();
    renderApp('/jobs');

    expect(await screen.findByRole('heading', { name: /2\s*runs/ })).toBeInTheDocument();
    const sync = row('Sync mail');
    expect(within(sync).getByText('Run #41')).toBeInTheDocument();
    expect(within(sync).getByText('Succeeded')).toBeInTheDocument();
    expect(within(sync).getByText('12 s')).toBeInTheDocument();
    expect(within(sync).getByText('12')).toBeInTheDocument();
    expect(within(sync).getByText('First try')).toBeInTheDocument();

    const send = row('Send digests');
    expect(within(send).getByText('Failed')).toBeInTheDocument();
    expect(within(send).getByText('850 ms')).toBeInTheDocument();
    expect(within(send).getByText('Retry 2')).toBeInTheDocument();
    expect(within(send).getByText('digest_wait_timeout')).toBeInTheDocument();
    expect(within(send).getByText('Not retried')).toBeInTheDocument();

    expect(screen.queryByText('Refreshing while a job runs')).not.toBeInTheDocument();
    expect(requests(fetchMock)).toEqual([{ page: '1', page_size: '20' }]);
  });

  it('expands a run into its steps', async () => {
    api();
    renderApp('/jobs');
    await screen.findByText('Sync mail');

    await userEvent.click(within(row('Sync mail')).getByRole('button', { name: /expand/i }));

    const steps = await screen.findByRole('list', { name: 'Steps' });
    const [ingest, classify] = within(steps).getAllByRole('listitem');
    expect(ingest).toHaveTextContent('ingest');
    expect(ingest).toHaveTextContent('processed12');
    expect(ingest).toHaveTextContent('duration_ms4.2 s');
    expect(ingest).toHaveTextContent('skipped1');
    expect(classify).toHaveTextContent('duration_ms7.3 s');
    expect(screen.getByText('sync_run_id').nextSibling).toHaveTextContent('9');
  });

  it('marks a running job and refreshes on its own', async () => {
    api(() =>
      jsonResponse(
        jobPage({
          items: [jobRun({ status: 'running', finished_at: null, details: {} })],
          total: 1,
        }),
      ),
    );
    renderApp('/jobs');

    expect(await screen.findByText('Refreshing while a job runs')).toBeInTheDocument();
    const running = row('Sync mail');
    expect(within(running).getByText('Running')).toBeInTheDocument();
    expect(within(running).getByText('Running…')).toBeInTheDocument();
  });

  it('reads the filters from the address and offers to clear an empty result', async () => {
    const fetchMock = api(() => jsonResponse(jobPage({ items: [], total: 0 })));
    const { router } = renderApp('/jobs?job=sync&job=send&status=failed');

    expect(await screen.findByText('No runs match these filters')).toBeInTheDocument();
    expect(requests(fetchMock)).toEqual([
      { job_name: ['sync', 'send'], status: 'failed', page: '1', page_size: '20' },
    ]);
    await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    await waitFor(() => expect(router.state.location.search).toBe(''));
    expect(await screen.findByText('No job runs yet')).toBeInTheDocument();
  });

  it('shows a failed load in place', async () => {
    api(() => jsonResponse({ error: { code: 'internal_error', details: [] } }, 500));
    renderApp('/jobs');

    expect(
      await screen.findByRole('heading', { name: 'The job log could not be loaded' }),
    ).toBeInTheDocument();
  });

  it('is translated in Chinese', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api(undefined, 'zh-CN');
    renderApp('/jobs');

    expect(await screen.findByText('同步邮件')).toBeInTheDocument();
    expect(screen.getByText('第 2 次尝试')).toBeInTheDocument();
    expect(screen.getByText('不再重试')).toBeInTheDocument();
  });
});
