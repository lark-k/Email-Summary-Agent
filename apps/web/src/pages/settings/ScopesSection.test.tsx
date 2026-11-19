import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { ScopeItem } from '@/api/scopes';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS } from '@/test/overview';
import { renderApp } from '@/test/renderApp';
import { CATEGORIES, configStatus } from '@/test/settings';
import { CUSTOMERS } from '@/test/threads';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'admin', language: 'en' };
const MEMBER = { id: 2, email: 'bob@example.com', name: 'Bob', role: 'viewer', enabled: true };
const scope = (id: number, name: string): ScopeItem => ({
  id,
  name,
  group_ids: [GROUPS[0]!.id],
  category_ids: [],
  customer_ids: [],
  user_ids: [MEMBER.id],
});

function api(initial: ScopeItem[] = []) {
  let scopes = initial;
  return mockFetch({
    '/api/me': () => jsonResponse(PROFILE),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', database: 'ok', version: '0.1.0' }),
    '/api/configs': () => jsonResponse(configStatus()),
    '/api/settings/groups': () => jsonResponse(GROUPS),
    '/api/categories': () => jsonResponse(CATEGORIES),
    '/api/customers': () => jsonResponse(CUSTOMERS),
    '/api/scopes/users': () => jsonResponse([MEMBER]),
    '/api/scopes': (_, init) => {
      if (init.method === 'POST') {
        const created = { ...JSON.parse(String(init.body)), id: 3 } as ScopeItem;
        scopes = [...scopes, created];
        return jsonResponse(created, 201);
      }
      return jsonResponse(scopes);
    },
    '/api/scopes/1': (_, init) => {
      if (init.method === 'DELETE') {
        scopes = scopes.filter((s) => s.id !== 1);
        return new Response(null, { status: 204 });
      }
      const saved = { ...JSON.parse(String(init.body)), id: 1 } as ScopeItem;
      scopes = scopes.map((s) => (s.id === 1 ? saved : s));
      return jsonResponse(saved);
    },
  });
}

describe('department scope settings', () => {
  it('keeps the same configuration banner when switching between customers and scopes', async () => {
    api();
    renderApp('/settings?section=customers');
    const status = await screen.findByText('Processing uses the latest settings');

    await userEvent.click(screen.getByRole('link', { name: /^Department scopes/ }));
    expect(await screen.findByRole('button', { name: 'Create scope' })).toBeInTheDocument();
    expect(screen.getByText('Processing uses the latest settings')).toBe(status);

    const customers = screen.getByRole('link', { name: /^Customers/ });
    await userEvent.click(customers);
    expect(customers).toHaveAttribute('aria-current', 'page');
    expect(screen.getByText('Processing uses the latest settings')).toBe(status);
  });

  it('creates a scope with three dimensions and members using numeric IDs', async () => {
    const fetchMock = api();
    renderApp('/settings?section=scopes');
    await userEvent.click(await screen.findByRole('button', { name: 'Create scope' }));
    const dialog = within(screen.getByRole('dialog'));
    await userEvent.type(dialog.getByLabelText('Scope name'), 'Sales');
    const choose = async (field: string, label: string) => {
      const select = dialog.getByRole('combobox', { name: field });
      await userEvent.click(select);
      await userEvent.type(select, label);
      await userEvent.click(
        await screen.findByText(
          (text, element) =>
            !!element?.classList.contains('ant-select-item-option-content') && text.includes(label),
        ),
      );
      await userEvent.click(dialog.getByLabelText('Scope name'));
    };
    await choose('Mail groups', GROUPS[0]!.name);
    await choose('Categories', CATEGORIES[0]!.name);
    await choose('Customers', CUSTOMERS[0]!.name);
    await choose('Members', 'bob@example.com');
    await userEvent.click(dialog.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const post = fetchMock.mock.calls.find(
      ([url, init]) => url === '/api/scopes' && init?.method === 'POST',
    );
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      name: 'Sales',
      group_ids: [GROUPS[0]!.id],
      category_ids: [CATEGORIES[0]!.id],
      customer_ids: [CUSTOMERS[0]!.id],
      user_ids: [MEMBER.id],
    });
  });

  it('keeps a user in multiple scopes and saves unrestricted dimensions as empty arrays', async () => {
    const fetchMock = api([scope(1, 'Sales'), scope(2, 'Support')]);
    renderApp('/settings?section=scopes');
    const row = (await screen.findByText('Sales')).closest('tr')!;
    await userEvent.click(within(row).getByRole('button', { name: 'Edit' }));
    const dialog = within(screen.getByRole('dialog'));
    await userEvent.clear(dialog.getByLabelText('Scope name'));
    await userEvent.type(dialog.getByLabelText('Scope name'), 'Sales team');
    await userEvent.click(dialog.getByRole('button', { name: 'Save' }));
    await screen.findByText('Sales team');
    expect(screen.getByText('Support')).toBeInTheDocument();
    const patch = fetchMock.mock.calls.find(
      ([url, init]) => url === '/api/scopes/1' && init?.method === 'PATCH',
    );
    expect(JSON.parse(String(patch?.[1]?.body))).toMatchObject({
      category_ids: [],
      customer_ids: [],
      user_ids: [MEMBER.id],
    });
  });

  it('requires confirmation before deleting a scope', async () => {
    const fetchMock = api([scope(1, 'Sales')]);
    renderApp('/settings?section=scopes');
    await userEvent.click(await screen.findByRole('button', { name: 'Delete scope' }));
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(false);
    const buttons = screen.getAllByRole('button', { name: 'Delete scope' });
    await userEvent.click(buttons[buttons.length - 1]!);
    await screen.findByText('No department scopes yet');
  });
});
