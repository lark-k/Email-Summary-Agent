import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { UserItem } from '@/api/users';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { renderApp } from '@/test/renderApp';
import { configStatus } from '@/test/settings';

const ADMIN: UserItem = {
  id: 1,
  email: 'ada@example.com',
  name: 'Ada',
  role: 'admin',
  enabled: true,
  language: 'en',
};
const VIEWER: UserItem = { ...ADMIN, id: 2, email: 'bob@example.com', name: 'Bob', role: 'viewer' };

function api(profile = ADMIN, emailError?: string, createError?: string) {
  let users = [ADMIN, VIEWER];
  return mockFetch({
    '/api/me': () => jsonResponse(profile),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', database: 'ok', version: '0.1.0' }),
    '/api/configs': () => jsonResponse(configStatus()),
    '/api/users': (_, init) => {
      if (init.method !== 'POST') return jsonResponse(users);
      if (createError)
        return jsonResponse({ error: { code: 'conflict', details: [{ code: createError }] } }, 409);
      const row = { id: 3, enabled: true, language: 'en', ...JSON.parse(String(init.body)) };
      users = [...users, row];
      return jsonResponse(row, 201);
    },
    '/api/users/validate-email': () =>
      emailError
        ? jsonResponse(
            {
              error: {
                code: 'validation_failed',
                details: [{ field: 'body.email', code: emailError }],
              },
            },
            422,
          )
        : new Response(null, { status: 204 }),
    '/api/users/2': (_, init) => {
      const row = {
        ...users.find((user) => user.id === VIEWER.id),
        ...JSON.parse(String(init.body)),
      };
      users = [ADMIN, row, ...users.filter((user) => user.id > VIEWER.id)];
      return jsonResponse(row);
    },
  });
}

const usersPath = '/settings?section=users';
const viewerRow = () => within(screen.getByRole('row', { name: /bob@example.com/ }));
const dialog = () => within(screen.getByRole('dialog'));

describe('user settings', () => {
  it('creates a read-only user after preflight and links to department scopes', async () => {
    const fetchMock = api();
    const { router } = renderApp('/settings');
    await userEvent.click(await screen.findByRole('link', { name: /^Users/ }));
    expect(router.state.location.search).toBe('?section=users');
    expect(
      await screen.findByText(
        'Annotators see only assigned conversations. Viewers need a department scope to see mail.',
      ),
    ).toBeVisible();
    expect(screen.getByRole('link', { name: 'Manage department scopes' })).toHaveAttribute(
      'href',
      '/settings?section=scopes',
    );
    await userEvent.click(screen.getByRole('button', { name: 'Add user' }));
    await userEvent.type(dialog().getByLabelText('Email'), ' Carol@Example.com ');
    await userEvent.type(dialog().getByLabelText('Name'), ' Carol ');
    await userEvent.click(dialog().getByRole('button', { name: 'Add user' }));

    const row = within(await screen.findByRole('row', { name: /carol@example.com/ }));
    expect(row.getByText('Viewer')).toBeVisible();
    expect(row.getByText('Enabled')).toBeVisible();
    const posts = fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST');
    expect(posts.map(([url]) => url)).toEqual([
      '/api/users/validate-email',
      '/api/users?create_only=true',
    ]);
    expect(JSON.parse(String(posts[0]?.[1]?.body))).toEqual({ email: 'carol@example.com' });
    expect(JSON.parse(String(posts[1]?.[1]?.body))).toEqual({
      email: 'carol@example.com',
      name: 'Carol',
      role: 'viewer',
    });
  });

  it.each([
    ['carol@gmail.com', 'user_free_mail', '不能使用个人免费邮箱。'],
    ['carol@outside.test', 'user_outside_company', '此邮箱必须属于已生效的公司域名。'],
  ])('rejects %s before saving and shows the reason in Chinese', async (email, code, reason) => {
    const fetchMock = api({ ...ADMIN, language: 'zh-CN' }, code);
    renderApp(usersPath);
    await userEvent.click(await screen.findByRole('button', { name: '新增用户' }));
    await userEvent.type(dialog().getByLabelText('邮箱'), email);
    await userEvent.click(dialog().getByRole('button', { name: '新增用户' }));

    expect(await dialog().findByText(reason)).toBeInTheDocument();
    expect(dialog().getByLabelText('邮箱')).toHaveAttribute('aria-invalid', 'true');
    expect(
      fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST').map(([url]) => url),
    ).toEqual(['/api/users/validate-email']);
  });

  it('shows a duplicate address as a field error', async () => {
    api(ADMIN, undefined, 'user_email_taken');
    renderApp(usersPath);
    await userEvent.click(await screen.findByRole('button', { name: 'Add user' }));
    await userEvent.type(dialog().getByLabelText('Email'), VIEWER.email);
    await userEvent.click(dialog().getByRole('button', { name: 'Add user' }));
    expect(
      await dialog().findByText(
        'This email is already registered. Edit the existing user from the list.',
      ),
    ).toBeInTheDocument();
    expect(dialog().getByLabelText('Email')).toHaveAttribute('aria-invalid', 'true');
  });

  it.each([
    ['Admin', 'admin'],
    ['Annotator', 'annotator'],
  ])('changes a role to %s by ID and keeps the address read-only', async (label, role) => {
    const fetchMock = api();
    renderApp(usersPath);
    await screen.findByText(VIEWER.email);
    await userEvent.click(viewerRow().getByRole('button', { name: 'Edit' }));
    expect(dialog().getByLabelText('Email')).toHaveAttribute('readonly');
    await userEvent.clear(dialog().getByLabelText('Name'));
    await userEvent.type(dialog().getByLabelText('Name'), ' Robert ');
    await userEvent.click(dialog().getByRole('combobox', { name: 'Role' }));
    await userEvent.click(
      await screen.findByText(
        (name, element) =>
          name === label && element?.classList.contains('ant-select-item-option-content') === true,
      ),
    );
    await userEvent.click(dialog().getByRole('button', { name: 'Save' }));

    expect(await viewerRow().findByText('Robert')).toBeVisible();
    expect(viewerRow().getByText(label)).toBeVisible();
    const patch = fetchMock.mock.calls.find(
      ([url, init]) => url === '/api/users/2' && init?.method === 'PATCH',
    );
    expect(JSON.parse(String(patch?.[1]?.body))).toEqual({ name: 'Robert', role });
  });

  it('protects the signed-in admin and confirms both disabling and restoring another user', async () => {
    const fetchMock = api();
    renderApp(usersPath);
    const self = within(await screen.findByRole('row', { name: /ada@example.com/ }));
    expect(self.getByRole('button', { name: 'Disable ada@example.com' })).toBeDisabled();
    await userEvent.click(self.getByRole('button', { name: 'Edit' }));
    expect(dialog().getByRole('combobox', { name: 'Role' })).toBeDisabled();
    await userEvent.click(dialog().getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    await userEvent.click(viewerRow().getByRole('button', { name: 'Disable bob@example.com' }));
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false);
    await userEvent.click(await screen.findByRole('button', { name: 'Disable' }));
    expect(await viewerRow().findByText('Disabled')).toBeVisible();
    const patch = fetchMock.mock.calls.find(
      ([url, init]) => url === '/api/users/2' && init?.method === 'PATCH',
    );
    expect(JSON.parse(String(patch?.[1]?.body))).toEqual({ enabled: false });

    const enable = viewerRow().getByRole('button', { name: 'Enable bob@example.com' });
    expect(enable).toHaveTextContent('Enable');
    await waitFor(() => expect(enable).toBeEnabled());
    await userEvent.click(enable);
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(1);
    await userEvent.click(await screen.findByRole('button', { name: 'Enable' }));
    expect(await viewerRow().findByText('Enabled')).toBeVisible();
    expect(viewerRow().getByText('Viewer')).toBeVisible();
    const updates = fetchMock.mock.calls.filter(
      ([url, init]) => url === '/api/users/2' && init?.method === 'PATCH',
    );
    expect(updates.map(([, init]) => JSON.parse(String(init?.body)))).toEqual([
      { enabled: false },
      { enabled: true },
    ]);
  });

  it('does not fetch the list when a viewer opens the settings URL', async () => {
    const fetchMock = api(VIEWER);
    renderApp(usersPath);
    expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeVisible();
    expect(fetchMock.mock.calls.some(([url]) => url === '/api/users')).toBe(false);
  });
});
