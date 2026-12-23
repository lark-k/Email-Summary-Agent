import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { Assignment, AssignmentPage } from '@/api/assignments';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { renderApp } from '@/test/renderApp';
import { CATEGORIES } from '@/test/threads';

const root = '/api/annotations/assignments';
const batch = { id: 4, name: 'March' };
const suggested = '2026-12-23 Batch 1';
const assigned: Assignment = {
  id: 42,
  thread_id: 7,
  subject: 'Request for a demo',
  business_line: null,
  batch: batch.name,
  batch_id: batch.id,
  assignee_id: 2,
  assigned_by_id: 1,
  assigned_at: '2026-12-03T08:00:00Z',
  labeled: false,
  reviewed: false,
  review_status: 'unlabeled',
};
const other: Assignment = { ...assigned, id: 43, thread_id: 9, subject: 'Another request' };

function page(items: Assignment[]): AssignmentPage {
  const next = items.find((row) => !row.labeled);
  return {
    items,
    page: 1,
    page_size: 8,
    total: items.length,
    batches: [batch],
    suggested_batch: suggested,
    result_counts: {
      unlabeled: items.filter((row) => !row.labeled).length,
      platform: items.filter((row) => row.business_line === 'platform').length,
      license: items.filter((row) => row.business_line === 'license').length,
      disputed: items.filter((row) => row.review_status === 'disputed').length,
    },
    labeled: items.filter((row) => row.labeled).length,
    reviewed: items.filter((row) => row.reviewed).length,
    next_assignment_id: next?.id ?? null,
    next_thread_id: next?.thread_id ?? null,
  };
}

function session(role = 'annotator') {
  return {
    '/api/me': () =>
      jsonResponse({
        id: role === 'admin' ? 1 : 2,
        email: 'ada@example.com',
        name: 'Ada',
        role,
        language: 'en',
      }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', database: 'ok', version: '0.1.0' }),
  };
}

function detail(row: Assignment) {
  return jsonResponse({
    ...row,
    categories: CATEGORIES,
    predictions: { platform: null, license: null },
    messages: [
      {
        id: 10,
        sender_kind: 'customer',
        internal_date: row.assigned_at,
        cleaned_body: `Customer text ${row.id}`,
      },
    ],
    mine: row.labeled ? { is_license: false, value: 'demo', reason: '' } : null,
  });
}

function selectOption(name: string) {
  return screen.findByText(
    (value, element) =>
      value === name && !!element?.classList.contains('ant-select-item-option-content'),
  );
}

describe('personal labeling queue', () => {
  it('steps across pages and restores the selected assignment and batch without storing its content', async () => {
    const items = Array.from({ length: 9 }, (_, index) => ({
      ...assigned,
      id: 42 + index,
      thread_id: 7 + index,
      subject: 'Test subject ' + index,
    }));
    const requests: URL[] = [];
    mockFetch({
      ...session(),
      [root]: (url) => {
        requests.push(url);
        const params = url.searchParams;
        const number = params.get('anchor') === '50' ? 2 : Number(params.get('page'));
        return jsonResponse({
          ...page(items),
          page: number,
          items: items.slice((number - 1) * 8, number * 8),
        });
      },
      [root + '/42']: () => detail(items[0]!),
      [root + '/49']: () => detail(items[7]!),
      [root + '/50']: () => detail(items[8]!),
    });
    const user = userEvent.setup();
    const app = renderApp('/annotations?batch_id=4');
    expect(await screen.findByText('Customer text 42')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: /Test subject 7/ }));
    expect(await screen.findByText('Customer text 49')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByText('Customer text 50')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
    await user.type(screen.getByRole('textbox', { name: 'Reason' }), 'Private draft');
    expect(JSON.stringify(localStorage)).not.toMatch(
      /Test subject|Customer text|Private draft|March/,
    );
    app.unmount();
    renderApp('/annotations');
    expect(await screen.findByText('Customer text 50')).toBeVisible();
    expect(screen.getByRole('textbox', { name: 'Reason' })).toHaveValue('');
    const restored = requests.at(-1)!.searchParams;
    expect(restored.get('order')).toBe('assigned');
    expect(restored.get('batch_id')).toBe('4');
    expect(restored.get('anchor')).toBe('50');
    await user.click(screen.getByRole('button', { name: 'Previous' }));
    expect(await screen.findByText('Customer text 49')).toBeVisible();
    const resume = screen.getByRole('button', { name: 'Resume labeling' });
    expect(resume).toBeEnabled();
    await user.click(resume);
    expect(await screen.findByText('Customer text 42')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Resume labeling' })).toBeDisabled();
  });

  it('sends only the chosen License label and reason and allows completion without a model', async () => {
    const posts: unknown[] = [];
    let task = assigned;
    mockFetch({
      ...session(),
      [root]: () => jsonResponse(page([task])),
      [root + '/42']: () => detail(task),
      [root + '/42/label']: (_url, init) => {
        posts.push(JSON.parse(String(init.body)));
        task = { ...task, labeled: true, review_status: 'labeled', business_line: 'license' };
        return jsonResponse(task);
      },
    });
    const user = userEvent.setup();
    renderApp('/annotations');
    await user.click(await screen.findByRole('button', { name: 'Model suggestions' }));
    expect(screen.getAllByText('No prediction')).toHaveLength(2);
    await user.click(screen.getByRole('radio', { name: 'Yes' }));
    await user.click(screen.getByRole('radio', { name: 'Activation failure' }));
    await user.type(screen.getByRole('textbox', { name: 'Reason' }), 'The key would not activate.');
    await user.click(screen.getByRole('button', { name: 'Submit label' }));
    expect(await screen.findByText('All tasks complete')).toBeVisible();
    expect(posts).toEqual([
      {
        stage: 'classification',
        field: 'business_label',
        is_license: true,
        value: 'activation',
        reason: 'The key would not activate.',
      },
    ]);
  });

  it('redirects restricted routes, submits through the assignment and resumes the next task', async () => {
    let rows = [assigned, other];
    const posts: unknown[] = [];
    const fetchMock = mockFetch({
      ...session(),
      [root]: () => jsonResponse(page(rows)),
      [`${root}/42`]: () => detail(rows.find((row) => row.id === 42)!),
      [`${root}/43`]: () => detail(other),
      [`${root}/42/label`]: (_url, init) => {
        posts.push(JSON.parse(String(init.body)));
        const saved: Assignment = {
          ...assigned,
          labeled: true,
          review_status: 'labeled',
          business_line: 'platform',
        };
        rows = [other, saved];
        return jsonResponse(saved);
      },
    });
    const user = userEvent.setup();
    const app = renderApp('/threads/7');
    expect(await screen.findByText('Customer text 42')).toBeVisible();
    expect(app.router.state.location.pathname).toBe('/annotations');
    expect(screen.getByText('0 / 2 labeled')).toBeVisible();
    expect(screen.queryByRole('link', { name: 'Settings' })).toBeNull();
    expect(screen.queryByRole('link', { name: 'View thread' })).toBeNull();
    expect(screen.queryByText('Manage assignments')).toBeNull();
    await user.click(screen.getByRole('radio', { name: 'No' }));
    await user.click(screen.getByRole('radio', { name: 'Demo' }));
    await user.click(screen.getByRole('button', { name: 'Submit label' }));
    expect(await screen.findByText('Customer text 43')).toBeVisible();
    expect(screen.getByText('1 / 2 labeled')).toBeVisible();
    expect(screen.getByRole('group', { name: 'Label results' })).toHaveTextContent(
      'Unlabeled 1Platform 1',
    );
    expect(posts).toEqual([
      {
        stage: 'classification',
        field: 'business_label',
        is_license: false,
        value: 'demo',
        reason: '',
      },
    ]);
    app.unmount();
    renderApp('/annotations?view=assignments');
    expect(await screen.findByText('Customer text 43')).toBeVisible();
    expect(
      fetchMock.mock.calls.every(
        ([url]) =>
          String(url).startsWith(root) ||
          ['/api/me', '/api/auth/config', '/health'].includes(String(url)),
      ),
    ).toBe(true);
  });

  it('distinguishes completed work from an empty queue and drops a transferred conversation', async () => {
    const saved: Assignment = {
      ...assigned,
      reviewed: true,
      labeled: true,
      business_line: 'platform',
      review_status: 'reviewed',
    };
    let rows = [saved];
    const fetchMock = mockFetch({
      ...session(),
      [root]: () => jsonResponse(page(rows)),
      [`${root}/42`]: () =>
        rows.length
          ? detail(saved)
          : jsonResponse({ error: { code: 'not_found', details: [] } }, 404),
    });
    const { queryClient } = renderApp('/annotations?batch=March');
    expect(await screen.findByText('All tasks complete')).toBeVisible();
    expect(screen.getByText('1 reviewed')).toBeVisible();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('batch=March'))).toBe(true);
    await userEvent.click(screen.getByRole('button', { name: /Request for a demo/ }));
    expect(await screen.findByText('Customer text 42')).toBeVisible();
    expect(screen.getByRole('radio', { name: 'Demo' })).toBeChecked();
    rows = [];
    await act(() => queryClient.invalidateQueries({ queryKey: ['annotations', 'assignments'] }));
    expect(await screen.findByText('No matching assignments')).toBeVisible();
    expect(screen.queryByText('Customer text 42')).toBeNull();
    expect(screen.queryByText('All tasks complete')).toBeNull();
  });

  it('opens a submitted label when filtering results and preserves the batch ID', async () => {
    const saved: Assignment = {
      ...assigned,
      labeled: true,
      business_line: 'platform',
      review_status: 'labeled',
    };
    const requests: URL[] = [];
    mockFetch({
      ...session(),
      [root]: (url) => {
        requests.push(url);
        return jsonResponse(page([saved]));
      },
      [`${root}/42`]: () => detail(saved),
    });
    renderApp('/annotations?line=platform&batch_id=4');
    expect(await screen.findByText('Customer text 42')).toBeVisible();
    expect(requests[0]?.searchParams.get('batch_id')).toBe('4');
    expect(requests[0]?.searchParams.get('business_line')).toBe('platform');
    expect(screen.getByRole('group', { name: 'Label results' })).toHaveTextContent('Platform 1');
  });

  it('switches from an existing result to pending tasks in the same batch', async () => {
    const saved: Assignment = {
      ...other,
      labeled: true,
      review_status: 'labeled',
      business_line: 'license',
    };
    const requests: URL[] = [];
    mockFetch({
      ...session(),
      [root]: (url) => {
        requests.push(url);
        return jsonResponse(
          page(url.searchParams.get('status') === 'unlabeled' ? [assigned] : [saved]),
        );
      },
      [`${root}/43`]: () => detail(saved),
      [`${root}/42`]: () => detail(assigned),
    });
    const user = userEvent.setup();
    const { router } = renderApp('/annotations?line=license&batch_id=4');
    expect(await screen.findByText('Customer text 43')).toBeVisible();
    await user.click(screen.getByRole('combobox', { name: 'Filter by label result' }));
    await user.click(await selectOption('Unlabeled'));
    expect(await screen.findByText('Customer text 42')).toBeVisible();
    expect(requests.at(-1)?.searchParams.has('business_line')).toBe(false);
    expect(requests.at(-1)?.searchParams.get('status')).toBe('unlabeled');
    expect(router.state.location.search).toBe('?status=unlabeled&batch_id=4');
  });

  it('does not request any conversation when there is no assignment', async () => {
    const fetchMock = mockFetch({ ...session(), [root]: () => jsonResponse(page([])) });
    renderApp('/settings');
    expect(await screen.findByText('No conversations assigned yet')).toBeVisible();
    expect(fetchMock.mock.calls.some(([url]) => String(url).startsWith(root + '/'))).toBe(false);
  });
});

const adminRoutes = {
  ...session('admin'),
  '/api/users': () =>
    jsonResponse([
      { id: 1, role: 'admin', enabled: true, email: 'admin@example.com' },
      { id: 2, role: 'annotator', enabled: true, email: 'ada@example.com' },
      { id: 3, role: 'annotator', enabled: true, email: 'bob@example.com' },
      { id: 4, role: 'annotator', enabled: false, email: 'off@example.com' },
    ]),
  '/api/annotations/threads': () =>
    jsonResponse({
      items: [
        { id: 7, subject: assigned.subject, review_status: 'unlabeled', business_line: null },
      ],
      page: 1,
      page_size: 8,
      total: 1,
      result_counts: { unlabeled: 1, platform: 0, license: 0, disputed: 0 },
    }),
};

async function openAssignment(user: ReturnType<typeof userEvent.setup>) {
  const open = await screen.findByRole('button', { name: 'New assignment' });
  await waitFor(() => expect(open).toBeEnabled());
  await user.click(open);
  return within(await screen.findByRole('dialog'));
}

async function assignToAda(
  user: ReturnType<typeof userEvent.setup>,
  create: ReturnType<typeof within>,
) {
  await user.click(create.getByRole('combobox', { name: 'Annotator' }));
  expect(screen.queryByText('off@example.com')).toBeNull();
  await user.click(await selectOption('ada@example.com'));
  await user.click(create.getByText('Choose conversations'));
  const row = await create.findByRole('row', { name: /Request for a demo/ });
  await user.click(within(row).getByRole('checkbox'));
  expect(create.getByRole('button', { name: 'Assign' })).toBeEnabled();
  await user.click(create.getByRole('button', { name: 'Assign' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
}

describe('admin assignment controls', () => {
  it('filters candidate results without sending a category or reserving the preview name', async () => {
    const posts: unknown[] = [];
    const requests: URL[] = [];
    const actual = { id: 7, name: '2026-12-23 Batch 2' };
    mockFetch({
      ...adminRoutes,
      '/api/annotations/threads': (url) => {
        requests.push(url);
        const filtered = url.searchParams.get('business_line') === 'license';
        return jsonResponse({
          items: [
            {
              id: 7,
              subject: assigned.subject,
              review_status: 'reviewed',
              business_line: 'license',
            },
          ],
          page: 1,
          page_size: 8,
          total: filtered ? 1 : 15,
          result_counts: {
            unlabeled: filtered ? 0 : 12,
            platform: filtered ? 0 : 2,
            license: 1,
            disputed: 0,
          },
        });
      },
      [root]: (_url, init) => {
        if (init.method === 'POST') {
          posts.push(JSON.parse(String(init.body)));
          return jsonResponse({ ids: [42], batch: actual }, 201);
        }
        return jsonResponse({
          ...page(posts.length ? [{ ...assigned, batch_id: actual.id, batch: actual.name }] : []),
          batches: posts.length ? [actual] : [],
        });
      },
    });
    renderApp('/annotations?view=assignments');
    const user = userEvent.setup();
    expect(await screen.findByText('No tasks assigned yet')).toBeVisible();
    const create = await openAssignment(user);
    expect(create.getByRole('radio', { name: 'Add to existing batch' })).toBeDisabled();
    expect(create.getByRole('textbox', { name: 'Batch name' })).toHaveValue(suggested);
    expect(create.queryByRole('combobox', { name: 'Business line' })).toBeNull();
    expect(await create.findByRole('group', { name: 'Label results' })).toHaveTextContent(
      'Unlabeled 12',
    );
    await user.click(create.getByRole('combobox', { name: 'Filter by label result' }));
    await user.click(await selectOption('License'));
    await waitFor(() =>
      expect(create.getByRole('group', { name: 'Label results' })).toHaveTextContent('Unlabeled 0'),
    );
    expect(requests.at(-1)?.searchParams.get('business_line')).toBe('license');
    await assignToAda(user, create);
    expect(posts).toEqual([{ assignee_ids: [2], thread_ids: [7] }]);
    expect(await screen.findByRole('row', { name: /2026-12-23 Batch 2/ })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Rename batch' })).toBeEnabled();
  });

  it('appends by ID and renames the selected batch without changing its progress', async () => {
    const posts: unknown[] = [];
    const patches: unknown[] = [];
    let current = batch;
    const completed: Assignment = {
      ...other,
      labeled: true,
      business_line: 'license',
      review_status: 'labeled',
    };
    mockFetch({
      ...adminRoutes,
      '/api/annotations/threads': () =>
        jsonResponse({
          items: [assigned, completed].map((row) => ({ ...row, id: row.thread_id })),
          page: 1,
          page_size: 8,
          total: 2,
          result_counts: page([assigned, completed]).result_counts,
        }),
      [root]: (_url, init) => {
        if (init.method === 'POST') {
          posts.push(JSON.parse(String(init.body)));
          return jsonResponse({ ids: [42], batch: current }, 201);
        }
        const rows = posts.length ? [assigned, completed] : [completed];
        return jsonResponse({
          ...page(rows.map((row) => ({ ...row, batch: current.name }))),
          batches: [current],
        });
      },
      [`${root}/batches/4`]: (_url, init) => {
        const body = JSON.parse(String(init.body));
        patches.push([init.method, body]);
        current = { id: 4, name: body.name };
        return jsonResponse(current);
      },
    });
    renderApp('/annotations?view=assignments');
    const user = userEvent.setup();
    const create = await openAssignment(user);
    await user.click(create.getByText('Add to existing batch'));
    expect(create.queryByRole('textbox', { name: 'Batch name' })).toBeNull();
    await user.click(create.getByRole('combobox', { name: 'Select existing batch' }));
    await user.click(await selectOption('March'));
    const existing = await create.findByRole('row', { name: /Another request/ });
    await user.click(within(existing).getByRole('checkbox'));
    await assignToAda(user, create);
    expect(posts).toEqual([{ batch_id: 4, assignee_ids: [2], thread_ids: [9, 7] }]);
    expect(await screen.findByText(/Duplicates skipped · 1/)).toBeInTheDocument();
    expect(await screen.findByText('1 / 2 labeled')).toBeVisible();
    await user.click(await screen.findByRole('button', { name: 'Rename batch' }));
    const rename = within(await screen.findByRole('dialog'));
    const input = rename.getByRole('textbox', { name: 'Batch name' });
    expect(input).toHaveValue('March');
    expect(rename.getByRole('button', { name: 'Save' })).toBeDisabled();
    await user.clear(input);
    await user.type(input, ' April ');
    await user.click(rename.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('row', { name: /Another request.*April/ })).toBeVisible();
    expect(patches).toEqual([['PATCH', { name: 'April' }]]);
    expect(screen.getByText('1 / 2 labeled')).toBeVisible();
    expect(screen.getByRole('group', { name: 'Label results' })).toHaveTextContent('License 1');
  });

  it('creates and reassigns a batch using only enabled annotators', async () => {
    let rows: Assignment[] = [];
    const posts: unknown[] = [];
    mockFetch({
      ...adminRoutes,
      [root]: (_url, init) => {
        if (init.method !== 'POST') return jsonResponse(page(rows));
        posts.push(JSON.parse(String(init.body)));
        rows = [assigned];
        return jsonResponse({ ids: [42], batch }, 201);
      },
      [`${root}/reassign`]: (_url, init) => {
        posts.push(JSON.parse(String(init.body)));
        rows = [{ ...assigned, id: 49, assignee_id: 3 }];
        return jsonResponse({ ids: [49] });
      },
    });
    renderApp('/annotations?view=assignments');
    const user = userEvent.setup();
    const create = await openAssignment(user);
    expect(create.getByRole('button', { name: 'Assign' })).toBeDisabled();
    const name = create.getByRole('textbox', { name: 'Batch name' });
    expect(name).toHaveValue(suggested);
    await user.clear(name);
    await user.type(name, ' March ');
    await assignToAda(user, create);
    expect(posts).toEqual([{ batch: 'March', assignee_ids: [2], thread_ids: [7] }]);
    const task = within(await screen.findByRole('row', { name: /ada@example.com/ }));
    await user.click(task.getByRole('checkbox'));
    await user.click(screen.getByRole('button', { name: 'Reassign' }));
    const transfer = within(await screen.findByRole('dialog'));
    await user.click(transfer.getByRole('combobox', { name: 'Annotator' }));
    await user.click(await selectOption('bob@example.com'));
    await user.click(transfer.getByRole('button', { name: 'Reassign' }));
    expect(await screen.findByRole('row', { name: /bob@example.com/ })).toBeVisible();
    expect(posts[1]).toEqual({ assignment_ids: [42], assignee_id: 3 });
  });
});
