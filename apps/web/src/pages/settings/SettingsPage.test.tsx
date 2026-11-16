import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { CategoryPriority, GeneralField, GeneralSettings } from '@/api/settings';
import i18n from '@/i18n';
import { RECIPIENT_RULES } from '@/test/digests';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS } from '@/test/overview';
import { renderApp } from '@/test/renderApp';
import { CATEGORY_PRIORITIES, configStatus, FILTERS, generalSettings } from '@/test/settings';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'admin', language: 'en' };

type Route = Parameters<typeof mockFetch>[0][string];

const body = (init: RequestInit) => JSON.parse(String(init.body)) as Record<string, unknown>;
const refused = (status: number, code: string, details: unknown[] = []) =>
  jsonResponse({ error: { code, details } }, status);

/** A saved field takes its value; null puts the environment value back. */
function patched(settings: GeneralSettings, update: Record<string, unknown>): GeneralSettings {
  const next = { ...settings, saved: [...settings.saved] };
  for (const [key, value] of Object.entries(update)) {
    const field = key as GeneralField;
    next.saved = next.saved.filter((saved) => saved !== field);
    if (value === null) {
      Object.assign(next, { [field]: settings.defaults[field] });
    } else {
      Object.assign(next, { [field]: value });
      next.saved.push(field);
    }
  }
  return next;
}

/** The settings API; saved general settings and priorities are kept for later reads. */
function api({
  role = 'admin',
  language = 'en',
  pending = false,
  routes = {},
}: { role?: string; language?: string; pending?: boolean; routes?: Record<string, Route> } = {}) {
  let general = generalSettings();
  let priorities: CategoryPriority[] = CATEGORY_PRIORITIES.map((row) => ({ ...row }));
  return mockFetch({
    '/api/me': () => jsonResponse({ ...PROFILE, role, language }),
    '/api/auth/config': () => jsonResponse({ mode: 'dev' }),
    '/health': () => jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' }),
    '/api/configs': () => jsonResponse(configStatus({ pending })),
    '/api/settings/general': (_url, init) => {
      if (init.method === 'PATCH') general = patched(general, body(init));
      return jsonResponse(general);
    },
    '/api/settings/groups': (_url, init) =>
      init.method === 'POST'
        ? jsonResponse({ id: 3, ...body(init), created_at: '', updated_at: '' }, 201)
        : jsonResponse(GROUPS),
    '/api/settings/groups/2': (_url, init) => jsonResponse({ ...GROUPS[1], ...body(init) }),
    '/api/settings/priorities': () => jsonResponse(priorities),
    '/api/settings/priorities/inquiry': (_url, init) => {
      const { priority } = body(init) as Pick<CategoryPriority, 'priority'>;
      priorities = priorities.map((row) =>
        row.category === 'inquiry' ? { ...row, priority } : row,
      );
      return jsonResponse(priorities.find((row) => row.category === 'inquiry'));
    },
    '/api/settings/recipient-rules': (_url, init) =>
      init.method === 'POST'
        ? jsonResponse({ ...RECIPIENT_RULES[0], id: 3, ...body(init) }, 201)
        : jsonResponse(RECIPIENT_RULES),
    '/api/settings/recipient-rules/2': (_url, init) =>
      jsonResponse({ ...RECIPIENT_RULES[1], ...body(init) }),
    '/api/settings/recipient-rules/1': () =>
      refused(409, 'conflict', [{ code: 'rule_has_digests' }]),
    '/api/settings/filters': (_url, init) =>
      init.method === 'POST'
        ? jsonResponse({ ...FILTERS[1], id: 13, ...body(init) }, 201)
        : jsonResponse(FILTERS),
    '/api/settings/filters/11': (_url, init) => jsonResponse({ ...FILTERS[1], ...body(init) }),
    '/api/settings/filters/12': () => jsonResponse(undefined, 204),
    ...routes,
  });
}

const calls = (fetchMock: ReturnType<typeof api>, path: string, method?: string) =>
  fetchMock.mock.calls
    .map(([input, init]) => ({ url: new URL(String(input), 'http://localhost'), init }))
    .filter(({ url, init }) => url.pathname === path && (!method || init?.method === method))
    .map(({ init }) => (init?.body ? JSON.parse(String(init.body)) : undefined));

const row = (text: string) => screen.getByText(text).closest('tr')!;
const list = (title: string) => screen.getByRole('region', { name: new RegExp(`^${title}`) });

describe('settings page', () => {
  it('opens on the general section and moves between sections through the URL', async () => {
    api();
    const { router } = renderApp('/settings');

    expect(await screen.findByRole('heading', { name: /Company domains/ })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /^General/ })).toHaveAttribute('aria-current', 'page');
    expect(await screen.findByText('Processing uses the latest settings')).toBeInTheDocument();
    expect(screen.getByText('a1b2c3d4')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('link', { name: /^Recipient rules/ }));

    await waitFor(() => expect(router.state.location.search).toBe('?section=recipients'));
    expect(await screen.findByRole('heading', { name: /2 recipient rules/ })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /^Recipient rules/ })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });

  it('says when saved changes wait in the candidate configuration', async () => {
    api({ pending: true });
    renderApp('/settings?section=filters');

    const title = await screen.findByText('Saved changes are waiting for activation');
    const banner = title.closest<HTMLElement>('[role="status"]')!;
    expect(within(banner).getByText('a1b2c3d4')).toBeInTheDocument();
    expect(within(banner).getByText('ffee0011')).toBeInTheDocument();
  });

  it('shows a section that could not load, with a retry', async () => {
    api({ routes: { '/api/settings/filters': () => refused(500, 'internal_error') } });
    renderApp('/settings?section=filters');

    expect(await screen.findByText('The settings could not be loaded')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
  });

  it('is translated in Chinese', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api({ language: 'zh-CN' });
    renderApp('/settings?section=groups');

    expect(await screen.findByRole('heading', { name: /2 个 Group/ })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /^常规/ })).toBeInTheDocument();
    expect(screen.getAllByText('进入候选配置').length).toBeGreaterThan(0);
  });
});

describe('general settings', () => {
  it('saves only the changed fields', async () => {
    const fetchMock = api();
    renderApp('/settings');
    const logs = await screen.findByRole('spinbutton', { name: /Delivery and job logs/ });
    const save = screen.getByRole('button', { name: 'Save changes' });
    expect(save).toBeDisabled();
    expect(screen.getByText('All changes are saved.')).toBeInTheDocument();

    await userEvent.clear(logs);
    await userEvent.type(logs, '30');

    expect(await screen.findByText('1 unsaved change')).toBeInTheDocument();
    await userEvent.click(save);

    expect(await screen.findByText('Settings saved. They apply now.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/general', 'PATCH')).toEqual([
      { log_retention_days: 30 },
    ]);
    expect(await screen.findByText('All changes are saved.')).toBeInTheDocument();
    expect(screen.getByText('Default from the environment: 90 days')).toBeInTheDocument();
  });

  it('shows values the server changed meanwhile, such as after a rollback', async () => {
    let general = generalSettings();
    api({ routes: { '/api/settings/general': () => jsonResponse(general) } });
    renderApp('/settings');
    const domains = await screen.findByRole('combobox', { name: 'Domains' });
    expect(within(domains.closest('.ant-select')!).getByText('example.com')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('link', { name: /^Groups/ }));
    await screen.findByRole('heading', { name: /2 groups/ });
    general = { ...general, company_domains: ['restored.example'] };
    await userEvent.click(screen.getByRole('link', { name: /^General/ }));

    const again = await screen.findByRole('combobox', { name: 'Domains' });
    expect(
      await within(again.closest('.ant-select')!).findByText('restored.example'),
    ).toBeInTheDocument();
    expect(screen.getByText('All changes are saved.')).toBeInTheDocument();
  });

  it('says company domain changes wait for activation', async () => {
    const fetchMock = api();
    renderApp('/settings');
    const domains = await screen.findByRole('combobox', { name: 'Domains' });

    await userEvent.type(domains, 'Corp.Example.com,');
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(
      await screen.findByText(
        'Settings saved. Company domain changes wait in the candidate configuration.',
      ),
    ).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/general', 'PATCH')).toEqual([
      { company_domains: ['example.com', 'corp.example.com'] },
    ]);
  });

  it('checks values before saving', async () => {
    const fetchMock = api();
    renderApp('/settings');
    const domains = await screen.findByRole('combobox', { name: 'Domains' });

    await userEvent.type(domains, 'not_a_domain,');
    const bodies = screen.getByRole('spinbutton', { name: /Mail bodies/ });
    await userEvent.clear(bodies);
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(await screen.findByText('Not a valid domain: not_a_domain')).toBeInTheDocument();
    expect(await screen.findByText('Enter a number of days.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/general', 'PATCH')).toEqual([]);
  });

  it('shows a refused value under its field', async () => {
    api({
      routes: {
        '/api/settings/general': (_url, init) =>
          init.method === 'PATCH'
            ? refused(422, 'validation_failed', [
                { field: 'body.company_domains.1', code: 'invalid_domain' },
              ])
            : jsonResponse(generalSettings()),
      },
    });
    renderApp('/settings');
    const domains = await screen.findByRole('combobox', { name: 'Domains' });

    await userEvent.type(domains, 'corp.example.com,');
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(
      await screen.findByText('Enter a valid domain, such as example.com.'),
    ).toBeInTheDocument();
    expect(screen.getByText('1 unsaved change')).toBeInTheDocument();
  });

  it('goes back to the environment value of one field', async () => {
    const fetchMock = api();
    renderApp('/settings');
    const foot = await screen.findByText('Default from the environment: 180 days');
    expect(screen.getAllByText('Uses the default from the environment.')).toHaveLength(5);

    await userEvent.click(within(foot).getByRole('button', { name: 'Use default' }));

    expect(await screen.findByText('Back to the default value.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/general', 'PATCH')).toEqual([
      { body_retention_days: null },
    ]);
    expect(screen.getByRole('spinbutton', { name: /Mail bodies/ })).toHaveValue('180');
    expect(screen.getAllByText('Uses the default from the environment.')).toHaveLength(6);
    expect(screen.getByText('All changes are saved.')).toBeInTheDocument();
  });

  it('asks before leaving with unsaved changes', async () => {
    api();
    const { router } = renderApp('/settings');
    const logs = await screen.findByRole('spinbutton', { name: /Delivery and job logs/ });
    await userEvent.clear(logs);
    await userEvent.type(logs, '45');
    await screen.findByText('1 unsaved change');

    await userEvent.click(screen.getByRole('link', { name: /^Groups/ }));
    const ask = await screen.findByRole('dialog');
    expect(ask).toHaveTextContent('Leave without saving?');
    await userEvent.click(within(ask).getByRole('button', { name: 'Keep editing' }));

    expect(router.state.location.search).toBe('');
    expect(logs).toHaveValue('45');

    await userEvent.click(screen.getByRole('link', { name: /^Groups/ }));
    const again = (await screen.findAllByRole('dialog')).at(-1)!;
    await userEvent.click(within(again).getByRole('button', { name: 'Discard changes' }));

    await waitFor(() => expect(router.state.location.search).toBe('?section=groups'));
  });

  it('lets viewers look but not change anything', async () => {
    api({ role: 'viewer' });
    renderApp('/settings');

    expect(await screen.findByRole('spinbutton', { name: /Mail bodies/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
    expect(screen.getByText('Only admins can change settings.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Use default' })).not.toBeInTheDocument();
  });
});

describe('groups', () => {
  it('lists groups and turns one off', async () => {
    const fetchMock = api();
    renderApp('/settings?section=groups');

    await screen.findByText('Support');
    expect(within(row('Support')).getByText('support.example.com')).toBeInTheDocument();
    expect(within(row('Sales')).getByText('Address only')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('switch', { name: 'Turn Sales on or off' }));

    expect(await screen.findByText('Sales is off.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/groups/2', 'PATCH')).toEqual([{ enabled: false }]);
  });

  it('adds a group', async () => {
    const fetchMock = api();
    renderApp('/settings?section=groups');
    await userEvent.click(await screen.findByRole('button', { name: 'Add group' }));

    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Saved to the candidate configuration.');
    await userEvent.type(within(dialog).getByLabelText('Name'), ' Billing ');
    await userEvent.type(within(dialog).getByLabelText('Group address'), 'Billing@Example.com');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add group' }));

    expect(await screen.findByText('Billing was added.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/groups', 'POST')).toEqual([
      { address: 'billing@example.com', name: 'Billing', list_id: null, enabled: true },
    ]);
  });

  it('checks the form and shows a taken address under its field', async () => {
    const fetchMock = api({
      routes: {
        '/api/settings/groups/2': () => refused(409, 'conflict', [{ code: 'address_taken' }]),
      },
    });
    renderApp('/settings?section=groups');
    await screen.findByText('Sales');
    await userEvent.click(within(row('Sales')).getByRole('button', { name: /Edit/ }));

    const dialog = await screen.findByRole('dialog');
    const address = within(dialog).getByLabelText('Group address');
    expect(address).toHaveValue('sales@example.com');
    await userEvent.clear(address);
    await userEvent.type(address, 'not-an-address');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    expect(await within(dialog).findByText('Enter a valid email address.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/groups/2', 'PATCH')).toEqual([]);

    await userEvent.clear(address);
    await userEvent.type(address, 'support@example.com');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));

    expect(
      await within(dialog).findByText('Another group already uses this address.'),
    ).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/groups/2', 'PATCH')).toEqual([
      { address: 'support@example.com', name: 'Sales', list_id: null, enabled: true },
    ]);
    expect(screen.getAllByText('Another group already uses this address.')).toHaveLength(1);
  });
});

describe('default priorities', () => {
  const priorityOf = (name: string) =>
    screen.getByRole('radiogroup', { name: `Priority of ${name}` });

  it('saves a priority as soon as it is picked', async () => {
    const fetchMock = api();
    renderApp('/settings?section=priorities');
    const totals = await screen.findByRole('list', { name: 'Categories by priority' });
    expect(totals).toHaveTextContent('High1Medium2Low1');

    await userEvent.click(within(priorityOf('Inquiry')).getByText('High'));

    expect(await screen.findByText('Inquiry now defaults to High.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/priorities/inquiry', 'PUT')).toEqual([
      { priority: 'high' },
    ]);
    expect(totals).toHaveTextContent('High2Medium1Low1');
  });

  it('shows the new priority at once and puts it back when saving fails', async () => {
    let fail: (() => void) | undefined;
    api({
      routes: {
        '/api/settings/priorities/inquiry': () =>
          new Promise<Response>((resolve) => {
            fail = () => resolve(refused(500, 'internal_error'));
          }),
      },
    });
    renderApp('/settings?section=priorities');
    const totals = await screen.findByRole('list', { name: 'Categories by priority' });

    await userEvent.click(within(priorityOf('Inquiry')).getByText('Low'));
    await waitFor(() => expect(totals).toHaveTextContent('High1Medium1Low2'));

    await waitFor(() => expect(fail).toBeDefined());
    act(() => fail?.());

    await waitFor(() => expect(totals).toHaveTextContent('High1Medium2Low1'));
    expect(
      await screen.findByText('The server could not complete the request.'),
    ).toBeInTheDocument();
  });
});

describe('recipient rules', () => {
  it('lists each rule with its scope and recipients', async () => {
    api({
      routes: {
        '/api/settings/recipient-rules': () =>
          jsonResponse([
            {
              ...RECIPIENT_RULES[0],
              group: { id: 2, address: 'sales@example.com', name: 'Sales' },
              category: 'inquiry',
              recipients: ['a@example.com', 'b@example.com', 'c@example.com'],
            },
            RECIPIENT_RULES[1],
          ]),
      },
    });
    renderApp('/settings?section=recipients');

    await screen.findByText('Sales daily');
    const daily = row('Sales daily');
    expect(daily).toHaveTextContent('Daily · English');
    expect(within(daily).getByText('Sales')).toBeInTheDocument();
    expect(await within(daily).findByText('Inquiry')).toBeInTheDocument();
    expect(within(daily).getByText('+1 more')).toBeInTheDocument();
    expect(within(daily).queryByText('c@example.com')).not.toBeInTheDocument();
    expect(within(daily).getByText('Always sends')).toBeInTheDocument();

    const weekly = row('Support weekly');
    expect(weekly).toHaveTextContent('Weekly · Chinese');
    expect(within(weekly).getByText('All threads')).toBeInTheDocument();
    expect(within(weekly).getByText('Skip when empty')).toBeInTheDocument();
  });

  it('adds a rule after checking its recipients', async () => {
    const fetchMock = api();
    renderApp('/settings?section=recipients');
    await userEvent.click(await screen.findByRole('button', { name: 'Add rule' }));

    const drawer = await screen.findByRole('dialog');
    await userEvent.type(within(drawer).getByLabelText('Name'), 'Billing daily');
    const recipients = within(drawer).getByRole('combobox', { name: 'Recipients' });
    await userEvent.type(recipients, 'Ops@Example.com, nope,');
    await userEvent.click(within(drawer).getByRole('button', { name: 'Add rule' }));

    expect(await within(drawer).findByText('Not a valid address: nope')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/recipient-rules', 'POST')).toEqual([]);

    const nope = within(drawer).getByText('nope').closest<HTMLElement>('.ant-tag')!;
    await userEvent.click(within(nope).getByLabelText('Close'));
    expect(within(drawer).queryByText('nope')).not.toBeInTheDocument();
    await userEvent.click(within(drawer).getByRole('button', { name: 'Add rule' }));

    expect(await screen.findByText('Billing daily was added.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/recipient-rules', 'POST')).toEqual([
      {
        name: 'Billing daily',
        period: 'daily',
        group_id: null,
        category: null,
        recipients: ['ops@example.com'],
        language: 'en',
        skip_if_empty: false,
        enabled: true,
      },
    ]);
  });

  it('edits a rule', async () => {
    const fetchMock = api();
    renderApp('/settings?section=recipients');
    await screen.findByText('Support weekly');
    await userEvent.click(within(row('Support weekly')).getByRole('button', { name: /Edit/ }));

    const drawer = await screen.findByRole('dialog');
    expect(drawer).toHaveTextContent('Edit recipient rule');
    await userEvent.click(within(drawer).getByRole('switch', { name: 'Skip when empty' }));
    await userEvent.click(within(drawer).getByRole('button', { name: 'Save' }));

    expect(await screen.findByText('Support weekly was saved.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/recipient-rules/2', 'PATCH')).toEqual([
      {
        name: 'Support weekly',
        period: 'weekly',
        group_id: null,
        category: null,
        recipients: ['ops@example.com'],
        language: 'zh-CN',
        skip_if_empty: false,
        enabled: true,
      },
    ]);
  });

  it('explains why a rule with digests cannot be deleted', async () => {
    const fetchMock = api();
    renderApp('/settings?section=recipients');
    await userEvent.click(await screen.findByRole('button', { name: 'Delete Sales daily' }));

    const confirm = await screen.findByRole('tooltip');
    expect(confirm).toHaveTextContent('Delete Sales daily?');
    await userEvent.click(within(confirm).getByRole('button', { name: 'Delete' }));

    expect(
      await screen.findByText('This rule has issued digests. Disable it instead of deleting it.'),
    ).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(true);
  });
});

describe('allow and block lists', () => {
  it('shows environment entries as read-only', async () => {
    api();
    renderApp('/settings?section=filters');

    const allowed = await screen.findByRole('region', { name: /^Allowed senders/ });
    expect(within(allowed).getByText('billing@vendor.example')).toBeInTheDocument();
    expect(within(allowed).getByText('Environment')).toBeInTheDocument();
    expect(within(allowed).queryByRole('button', { name: /billing@vendor.example/ })).toBeNull();
    expect(within(list('Blocked domains')).getByText('ads.example')).toBeInTheDocument();
    expect(within(list('Allowed domains')).getByText('No entries')).toBeInTheDocument();
  });

  it('adds an entry as the API stores it, and refuses a repeat', async () => {
    const fetchMock = api();
    renderApp('/settings?section=filters');
    await screen.findByText('ads.example');

    const keyword = screen.getByRole('textbox', { name: 'Add to Blocked keywords' });
    await userEvent.type(keyword, 'UNSUBSCRIBE{Enter}');
    expect(await screen.findByText('This entry is already in the list.')).toBeInTheDocument();

    const domain = screen.getByRole('textbox', { name: 'Add to Blocked domains' });
    await userEvent.type(domain, 'not a domain{Enter}');
    expect(
      await screen.findByText('Enter a valid domain, such as example.com.'),
    ).toBeInTheDocument();
    await userEvent.clear(domain);
    await userEvent.type(domain, ' @Spam.Example {Enter}');

    expect(await screen.findByText('spam.example was added.')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Add to Blocked domains' })).toHaveValue('');
    expect(calls(fetchMock, '/api/settings/filters', 'POST')).toEqual([
      { action: 'block', target: 'domain', value: 'spam.example' },
    ]);
  });

  it('shows an entry the server already has under the field', async () => {
    api({
      routes: {
        '/api/settings/filters': (_url, init) =>
          init.method === 'POST'
            ? refused(409, 'conflict', [{ code: 'entry_exists' }])
            : jsonResponse(FILTERS),
      },
    });
    renderApp('/settings?section=filters');
    await screen.findByText('ads.example');

    await userEvent.type(
      screen.getByRole('textbox', { name: 'Add to Allowed senders' }),
      'news@vendor.example{Enter}',
    );

    expect(
      await within(list('Allowed senders')).findByText('This entry is already in the list.'),
    ).toBeInTheDocument();
  });

  it('edits and removes console entries', async () => {
    const fetchMock = api();
    renderApp('/settings?section=filters');
    await screen.findByText('ads.example');

    await userEvent.click(screen.getByRole('button', { name: 'Edit ads.example' }));
    const edit = screen.getByRole('textbox', { name: 'Edit ads.example' });
    await userEvent.clear(edit);
    await userEvent.type(edit, 'Ads2.example{Enter}');

    expect(await screen.findByText('ads2.example was saved.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/filters/11', 'PATCH')).toEqual([
      { value: 'ads2.example' },
    ]);

    await userEvent.click(screen.getByRole('button', { name: 'Delete Unsubscribe' }));
    const confirm = await screen.findByRole('tooltip');
    expect(confirm).toHaveTextContent('Remove Unsubscribe from the list?');
    await userEvent.click(within(confirm).getByRole('button', { name: 'Delete' }));

    expect(await screen.findByText('Unsubscribe was removed.')).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.filter(
        ([input, init]) => String(input).endsWith('/filters/12') && init?.method === 'DELETE',
      ),
    ).toHaveLength(1);
  });

  it('cancels an edit with Escape', async () => {
    const fetchMock = api();
    renderApp('/settings?section=filters');
    await screen.findByText('ads.example');

    await userEvent.click(screen.getByRole('button', { name: 'Edit ads.example' }));
    await userEvent.type(screen.getByRole('textbox', { name: 'Edit ads.example' }), 'x{Escape}');

    expect(screen.queryByRole('textbox', { name: 'Edit ads.example' })).not.toBeInTheDocument();
    expect(screen.getByText('ads.example')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/filters/11', 'PATCH')).toEqual([]);
  });

  it('lets viewers look but not change anything', async () => {
    api({ role: 'viewer' });
    renderApp('/settings?section=filters');
    await screen.findByText('ads.example');

    expect(screen.getByRole('textbox', { name: 'Add to Blocked domains' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Edit ads.example' })).not.toBeInTheDocument();
  });
});
