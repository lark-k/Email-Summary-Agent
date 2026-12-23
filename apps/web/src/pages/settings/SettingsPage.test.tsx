import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { AffectedThread, CustomerItem } from '@/api/customers';
import type { CategoryItem, CategoryPriority, GeneralField, GeneralSettings } from '@/api/settings';
import i18n from '@/i18n';
import { RECIPIENT_RULES } from '@/test/digests';
import { jsonResponse, mockFetch } from '@/test/fetch';
import { GROUPS } from '@/test/overview';
import { renderApp } from '@/test/renderApp';
import { CUSTOMERS, customerItem } from '@/test/threads';
import {
  CATEGORIES,
  CATEGORY_PRIORITIES,
  categoryItem,
  configStatus,
  FILTERS,
  generalSettings,
} from '@/test/settings';

const PROFILE = { id: 1, email: 'ada@example.com', name: 'Ada', role: 'admin', language: 'en' };

const UNASSIGNED = { customer: null, source: null, conflict: false, candidates: [] };
const CONTOSO = { id: 0, name: 'Contoso' };
const NORTHWIND = { id: 1, name: 'Northwind Traders' };

/** What adding Contoso changes: an unassigned thread joins it, and one overlap now disagrees. */
const AFFECTED: AffectedThread[] = [
  {
    id: 31,
    subject: 'Contoso renewal',
    before: UNASSIGNED,
    after: { customer: CONTOSO, source: 'domain', conflict: false, candidates: [] },
  },
  {
    id: 32,
    subject: 'Shared mailbox question',
    before: { customer: NORTHWIND, source: 'domain', conflict: false, candidates: [] },
    after: { customer: null, source: null, conflict: true, candidates: [CONTOSO, NORTHWIND] },
  },
];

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

/** The settings API; saved general settings, priorities and categories are kept for later reads. */
function api({
  role = 'admin',
  language = 'en',
  pending = false,
  routes = {},
}: { role?: string; language?: string; pending?: boolean; routes?: Record<string, Route> } = {}) {
  let general = generalSettings();
  let priorities: CategoryPriority[] = CATEGORY_PRIORITIES.map((row) => ({ ...row }));
  let categories: CategoryItem[] = CATEGORIES.map((row) => ({ ...row }));
  const editCategory = (id: number, changes: Partial<CategoryItem>) => {
    categories = categories.map((row) => (row.id === id ? { ...row, ...changes } : row));
    return jsonResponse(categories.find((row) => row.id === id));
  };
  let customers: CustomerItem[] = CUSTOMERS.map((row) => ({ ...row }));
  const editCustomer = (id: number, changes: Partial<CustomerItem>) => {
    customers = customers.map((row) => (row.id === id ? { ...row, ...changes } : row));
    return customers.find((row) => row.id === id);
  };
  return mockFetch({
    '/api/customers': (_url, init) => {
      if (init.method !== 'POST') return jsonResponse(customers);
      const created = customerItem({ ...body(init), id: 3 });
      customers = [...customers, created];
      return jsonResponse(created, 201);
    },
    '/api/customers/reassignment-preview': () => jsonResponse(AFFECTED),
    '/api/customers/1': (_url, init) =>
      init.method === 'DELETE'
        ? refused(409, 'conflict', [{ code: 'customer_has_threads' }])
        : jsonResponse(editCustomer(1, body(init))),
    '/api/customers/2': (_url, init) => jsonResponse(editCustomer(2, body(init))),
    '/api/customers/1/reassignment-preview': () => jsonResponse([]),
    '/api/customers/1/reassignment': (_url, init) => {
      editCustomer(1, body(init));
      return jsonResponse([]);
    },
    '/api/customers/3/reassignment': (_url, init) => {
      editCustomer(3, body(init));
      return jsonResponse(AFFECTED);
    },
    '/api/categories': (_url, init) => {
      if (init.method !== 'POST') return jsonResponse(categories);
      const created = categoryItem({ ...body(init), id: 9, sort_order: 9, active: false });
      categories = [...categories, created];
      return jsonResponse(created, 201);
    },
    '/api/categories/order': (_url, init) => {
      const { ids } = body(init) as { ids: number[] };
      categories = ids.map((id, position) => ({
        ...categories.find((row) => row.id === id)!,
        sort_order: position,
      }));
      return jsonResponse(categories);
    },
    '/api/categories/2': (_url, init) => editCategory(2, body(init)),
    '/api/categories/6': (_url, init) => editCategory(6, body(init)),
    '/api/categories/2/archive': () => editCategory(2, { archived: true }),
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

const frozen = (hash: string) => ({
  strategy: 'single',
  models: [{ provider: 'f94', version: hash.repeat(64), languages: ['en', 'zh'], prompt: '' }],
  review: [],
  thresholds: {},
});
const defaults = {
  platform: { ...frozen('a'), fit_threshold: 0.7, sample_rate: 0.05 },
  license: { ...frozen('b'), renewal_cut: -0.5, specialist_cut: 0, probability_thresholds: {} },
};

describe('settings page', () => {
  it('keeps the same configuration banner when switching to classification and back', async () => {
    api({
      pending: true,
      routes: {
        '/api/settings/classification': () =>
          jsonResponse({ defaults, active: defaults, working: defaults }),
      },
    });
    renderApp('/settings?section=categories');
    const title = 'Saved changes are waiting for activation';
    const banner = (await screen.findByText(title)).closest<HTMLElement>('[role="status"]')!;
    await userEvent.click(screen.getByRole('link', { name: /^Classification and routing/ }));
    expect(await screen.findByText('Both default workflows are active')).toBeVisible();
    expect(screen.getByText(title).closest('[role="status"]')).toBe(banner);
    expect(within(banner).getByText('a1b2c3d4')).toBeVisible();
    expect(within(banner).getByText('ffee0011')).toBeVisible();
    expect(within(banner).getByText(/^saved /)).toBeVisible();
    await userEvent.click(screen.getByRole('link', { name: /^Categories/ }));
    expect(screen.getByText(title).closest('[role="status"]')).toBe(banner);
  });

  it('identifies the offline demo and its dispatch behavior', async () => {
    const models = [
      { provider: 'llm', version: 'fake-keywords', languages: ['en', 'zh'], prompt: '' },
    ];
    const active = {
      platform: { ...defaults.platform, models },
      license: { ...defaults.license, models },
    };
    api({
      routes: {
        '/api/settings/classification': () => jsonResponse({ defaults, active, working: active }),
      },
    });
    renderApp('/settings?section=classification');
    expect(await screen.findByText('Offline demo is active')).toBeVisible();
    expect(screen.getByText('Local keyword matching')).toBeVisible();
    expect(screen.getByText('Offline demo · Dispatch off')).toBeVisible();
    expect(screen.queryByText('Custom configuration · LLM')).not.toBeInTheDocument();
  });

  it('uses both defaults directly and stages only explicit advanced edits', async () => {
    let saved: Record<string, unknown> | undefined;
    api({
      routes: {
        '/api/settings/classification': (_url, init) => {
          if (init.method === 'PUT') saved = body(init);
          return jsonResponse({
            defaults,
            active: defaults,
            working: saved?.workflows ?? defaults,
          });
        },
      },
    });
    renderApp('/settings?section=classification');
    expect(await screen.findByText('Both default workflows are active')).toBeVisible();
    expect(await screen.findByText('Processing uses the latest settings')).toBeVisible();
    expect(screen.getAllByText('First message and follow-ups')[0]).toBeVisible();
    expect(
      screen.getAllByText('Local logistic regression with specialist checks')[0],
    ).toBeVisible();
    expect(screen.queryByText(/f94/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('switch')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save candidate' })).not.toBeInTheDocument();
    expect(saved).toBeUndefined();
    expect(screen.getAllByText('Advanced settings')).toHaveLength(2);
    for (const summary of screen.getAllByText('Advanced settings')) {
      expect(summary.closest('details')).not.toHaveAttribute('open');
    }
    await userEvent.click(screen.getAllByText('Advanced settings')[0]!);
    await userEvent.click(screen.getAllByRole('checkbox', { name: 'English' })[0]!);
    await userEvent.click(screen.getByRole('button', { name: 'Save candidate' }));
    await waitFor(() =>
      expect(saved).toMatchObject({
        workflows: { platform: { models: [{ languages: ['zh'] }] }, license: defaults.license },
      }),
    );
    expect(await screen.findByText('Changes to advanced settings await approval')).toBeVisible();
    expect(screen.queryByText(/f94/i)).not.toBeInTheDocument();
  });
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
    expect(screen.getAllByText('Uses the default from the environment.')).toHaveLength(4);

    await userEvent.click(within(foot).getByRole('button', { name: 'Use default' }));

    expect(await screen.findByText('Back to the default value.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/general', 'PATCH')).toEqual([
      { body_retention_days: null },
    ]);
    expect(screen.getByRole('spinbutton', { name: /Mail bodies/ })).toHaveValue('180');
    expect(screen.getAllByText('Uses the default from the environment.')).toHaveLength(5);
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

  it('denies viewers access to settings', async () => {
    const fetchMock = api({ role: 'viewer' });
    renderApp('/settings');
    expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([input]) => String(input).startsWith('/api/settings/'))).toBe(
      false,
    );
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

describe('customers', () => {
  const open = async (button: string) => {
    await userEvent.click(await screen.findByRole('button', { name: button }));
    return screen.findByRole('dialog');
  };

  it('lists customers with their domains, special addresses and key flag', async () => {
    api();
    renderApp('/settings?section=customers');

    expect(await screen.findByRole('heading', { name: /2 customers/ })).toBeInTheDocument();
    const northwind = row('Northwind Traders');
    expect(within(northwind).getByLabelText('Key customer')).toBeInTheDocument();
    expect(within(northwind).getByText('northwind.example')).toBeInTheDocument();
    expect(within(northwind).getByText('No addresses')).toBeInTheDocument();
    expect(within(northwind).getByRole('switch')).toBeChecked();
    const fabrikam = row('Fabrikam');
    expect(within(fabrikam).getByText('li@qq.com')).toBeInTheDocument();
    expect(within(fabrikam).getByText('No domains')).toBeInTheDocument();
    expect(within(fabrikam).getByText('Regular')).toBeInTheDocument();
  });

  it('says what to do when there are no customers', async () => {
    api({ routes: { '/api/customers': () => jsonResponse([]) } });
    renderApp('/settings?section=customers');

    expect(await screen.findByText('No customers yet')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add customer' })).toBeEnabled();
  });

  it('adds a customer without rules at once', async () => {
    const fetchMock = api();
    renderApp('/settings?section=customers');
    const dialog = await open('Add customer');

    await userEvent.type(within(dialog).getByLabelText('Display name'), ' Globex ');
    await userEvent.click(within(dialog).getByRole('switch', { name: 'Key customer' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add customer' }));

    expect(await screen.findByText('Globex was added.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/customers', 'POST')).toEqual([
      { name: 'Globex', key_customer: true, domains: [], emails: [] },
    ]);
    expect(calls(fetchMock, '/api/customers/reassignment-preview')).toEqual([]);
  });

  it('lists the threads new rules move and saves them only after confirming', async () => {
    const fetchMock = api();
    renderApp('/settings?section=customers');
    const dialog = await open('Add customer');
    await userEvent.type(within(dialog).getByLabelText('Display name'), 'Contoso');
    await userEvent.type(
      within(dialog).getByRole('combobox', { name: 'Domains' }),
      'Contoso.example,',
    );
    await userEvent.type(
      within(dialog).getByRole('combobox', { name: 'Special addresses' }),
      'Ada@Gmail.com,',
    );
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add customer' }));

    expect(await within(dialog).findByText('Confirm reassignment')).toBeInTheDocument();
    expect(dialog).toHaveTextContent('changes the customer of 2 earlier threads');
    expect(within(dialog).getByRole('list', { name: 'What changes' })).toHaveTextContent(
      '1move to Contoso0leave Contoso1wait for confirmation',
    );
    const joined = within(dialog).getByText('Contoso renewal').closest('tr')!;
    expect(within(joined).getByText('Unassigned')).toBeInTheDocument();
    expect(within(joined).getByText('Contoso')).toBeInTheDocument();
    const overlap = within(dialog).getByText('Shared mailbox question').closest('tr')!;
    expect(within(overlap).getByText('Northwind Traders')).toBeInTheDocument();
    expect(within(overlap).getByText('To confirm')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/customers', 'POST')).toEqual([]);

    await userEvent.click(within(dialog).getByRole('button', { name: 'Back to edit' }));
    expect(within(dialog).getByLabelText('Display name')).toHaveValue('Contoso');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add customer' }));
    await userEvent.click(
      await within(dialog).findByRole('button', { name: 'Confirm and reassign 2 threads' }),
    );

    expect(
      await screen.findByText('Contoso was saved and 2 threads were reassigned.'),
    ).toBeInTheDocument();
    const proposal = {
      name: 'Contoso',
      key_customer: false,
      domains: ['contoso.example'],
      emails: ['ada@gmail.com'],
    };
    expect(calls(fetchMock, '/api/customers/reassignment-preview')).toEqual([proposal, proposal]);
    expect(calls(fetchMock, '/api/customers', 'POST')).toEqual([
      { name: 'Contoso', key_customer: false, domains: [], emails: [] },
    ]);
    expect(calls(fetchMock, '/api/customers/3/reassignment')).toEqual([
      { domains: ['contoso.example'], emails: ['ada@gmail.com'] },
    ]);
    const customers = await screen.findByRole('region', { name: /^3 customers/ });
    const added = within(customers).getByText('Contoso').closest('tr')!;
    expect(await within(added).findByText('contoso.example')).toBeInTheDocument();
  });

  it('saves a rule change that moves no thread without asking', async () => {
    const fetchMock = api();
    renderApp('/settings?section=customers');
    const dialog = await open('Edit Northwind Traders');

    await userEvent.type(
      within(dialog).getByRole('combobox', { name: 'Domains' }),
      'northwind.cn,',
    );
    await userEvent.click(within(dialog).getByRole('switch', { name: 'Key customer' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));

    expect(
      await screen.findByText('Northwind Traders was saved. No earlier thread changes customer.'),
    ).toBeInTheDocument();
    expect(calls(fetchMock, '/api/customers/1/reassignment-preview')).toEqual([
      { domains: ['northwind.example', 'northwind.cn'] },
    ]);
    expect(calls(fetchMock, '/api/customers/1', 'PATCH')).toEqual([{ key_customer: false }]);
    expect(calls(fetchMock, '/api/customers/1/reassignment')).toEqual([
      { domains: ['northwind.example', 'northwind.cn'] },
    ]);
  });

  it('saves a new name without a preview', async () => {
    const fetchMock = api();
    renderApp('/settings?section=customers');
    const dialog = await open('Edit Northwind Traders');

    const name = within(dialog).getByLabelText('Display name');
    await userEvent.clear(name);
    await userEvent.type(name, 'Northwind');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));

    expect(await screen.findByText('Northwind was saved.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/customers/1', 'PATCH')).toEqual([{ name: 'Northwind' }]);
    expect(calls(fetchMock, '/api/customers/1/reassignment-preview')).toEqual([]);
  });

  it('shows a refused domain under its field before anything is saved', async () => {
    const fetchMock = api({
      routes: {
        '/api/customers/reassignment-preview': () =>
          refused(422, 'validation_failed', [
            { field: 'body.domains.0', code: 'free_mail_domain' },
          ]),
      },
    });
    renderApp('/settings?section=customers');
    const dialog = await open('Add customer');
    await userEvent.type(within(dialog).getByLabelText('Display name'), 'Shared');
    await userEvent.type(within(dialog).getByRole('combobox', { name: 'Domains' }), 'qq.com,');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add customer' }));

    expect(
      await within(dialog).findByText(/Free-mail domains such as gmail.com cannot identify/),
    ).toBeInTheDocument();
    expect(calls(fetchMock, '/api/customers', 'POST')).toEqual([]);
  });

  it('marks a key customer from the list', async () => {
    const fetchMock = api();
    renderApp('/settings?section=customers');
    await screen.findByText('Fabrikam');

    await userEvent.click(
      screen.getByRole('switch', { name: 'Mark Fabrikam as a key customer or not' }),
    );

    expect(await screen.findByText('Fabrikam is a key customer.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/customers/2', 'PATCH')).toEqual([{ key_customer: true }]);
  });

  it('explains why a customer with threads cannot be deleted', async () => {
    api();
    renderApp('/settings?section=customers');
    await userEvent.click(await screen.findByRole('button', { name: 'Delete Northwind Traders' }));

    const confirm = await screen.findByRole('tooltip');
    expect(confirm).toHaveTextContent('Delete Northwind Traders?');
    await userEvent.click(within(confirm).getByRole('button', { name: 'Delete' }));

    expect(
      await screen.findByText('Threads are assigned to this customer, so it cannot be deleted.'),
    ).toBeInTheDocument();
  });

  it('opens the form with a name suggested elsewhere', async () => {
    api();
    const { router } = renderApp('/settings?section=customers&add=Globex');

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByLabelText('Display name')).toHaveValue('Globex');
    await waitFor(() => expect(router.state.location.search).toBe('?section=customers'));
  });

  it('is translated in Chinese', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api({ language: 'zh-CN' });
    renderApp('/settings?section=customers');

    expect(await screen.findByRole('heading', { name: /2 个客户/ })).toBeInTheDocument();
    expect(within(row('Fabrikam')).getByText('普通')).toBeInTheDocument();
    expect(within(row('Northwind Traders')).getByText('无邮箱')).toBeInTheDocument();
  });

  it('denies viewers access to settings', async () => {
    const fetchMock = api({ role: 'viewer' });
    renderApp('/settings');
    expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([input]) => String(input).startsWith('/api/settings/'))).toBe(
      false,
    );
  });
});

describe('categories', () => {
  const names = () =>
    screen
      .getAllByRole('row')
      .slice(1)
      .map((tr) => tr.querySelector('strong')?.textContent);

  it('lists the catalog with what is in use and what waits for activation', async () => {
    api();
    renderApp('/settings?section=categories');

    expect(await screen.findByRole('heading', { name: /4 categories/ })).toBeInTheDocument();
    expect(names()).toEqual([
      'Quote( Extend)',
      'Inquiry',
      'Renewal',
      'Unclassified',
      'Demo',
      'Legacy',
    ]);
    const inquiry = row('Inquiry');
    expect(inquiry).toHaveTextContent('咨询');
    expect(within(inquiry).getByText('inquiry')).toBeInTheDocument();
    expect(within(inquiry).getByText('General product questions.')).toBeInTheDocument();
    expect(within(inquiry).getByText('In use')).toBeInTheDocument();

    const renewal = row('Renewal');
    expect(within(renewal).getByText('Waiting for activation')).toBeInTheDocument();
    expect(within(renewal).getByText('No description yet')).toBeInTheDocument();
    expect(within(row('Demo')).getByText('Archived after activation')).toBeInTheDocument();

    const legacy = row('Legacy');
    expect(within(legacy).getByText('Archived')).toBeInTheDocument();
    expect(within(legacy).queryByRole('button')).not.toBeInTheDocument();

    const unclassified = row('Unclassified');
    expect(within(unclassified).getByText('System')).toBeInTheDocument();
    expect(within(unclassified).getByRole('button', { name: 'Edit Unclassified' })).toBeEnabled();
    expect(
      within(unclassified).queryByRole('button', { name: /^Archive/ }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Move Quote( Extend) up' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Move Unclassified down' })).toBeDisabled();
  });

  it('adds a category with a code suggested by its English name', async () => {
    const fetchMock = api();
    renderApp('/settings?section=categories');
    await userEvent.click(await screen.findByRole('button', { name: 'Add category' }));

    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('activation needs a signed reason');
    await userEvent.type(within(dialog).getByLabelText('English name'), ' Contract Renewal');
    expect(within(dialog).getByLabelText('Code')).toHaveValue('contract_renewal');
    await userEvent.type(within(dialog).getByLabelText('Chinese name'), '合同续约');
    await userEvent.type(
      within(dialog).getByLabelText('Description (English)'),
      'Asks to renew a signed contract.',
    );
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add category' }));

    expect(
      await screen.findByText('Contract Renewal was added to the candidate configuration.'),
    ).toBeInTheDocument();
    expect(calls(fetchMock, '/api/categories', 'POST')).toEqual([
      {
        code: 'contract_renewal',
        name: 'Contract Renewal',
        name_zh: '合同续约',
        description_en: 'Asks to renew a signed contract.',
        description_zh: '',
      },
    ]);
    expect(
      await within(await waitFor(() => row('Contract Renewal'))).findByText(
        'Waiting for activation',
      ),
    ).toBeInTheDocument();
  });

  it('checks the code and shows a taken one under its field', async () => {
    const fetchMock = api({
      routes: {
        '/api/categories': (_url, init) =>
          init.method === 'POST'
            ? refused(409, 'conflict', [{ code: 'category_exists' }])
            : jsonResponse(CATEGORIES),
      },
    });
    renderApp('/settings?section=categories');
    await userEvent.click(await screen.findByRole('button', { name: 'Add category' }));

    const dialog = await screen.findByRole('dialog');
    await userEvent.type(within(dialog).getByLabelText('English name'), 'Inquiry');
    await userEvent.type(within(dialog).getByLabelText('Chinese name'), '咨询');
    const code = within(dialog).getByLabelText('Code');
    await userEvent.clear(code);
    await userEvent.type(code, 'Bad Code');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add category' }));
    expect(
      await within(dialog).findByText(
        'Use lowercase letters, digits and underscores, starting with a letter.',
      ),
    ).toBeInTheDocument();
    expect(calls(fetchMock, '/api/categories', 'POST')).toEqual([]);

    await userEvent.clear(code);
    await userEvent.type(code, 'inquiry');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add category' }));

    expect(
      await within(dialog).findByText('Another category already uses this code or English name.'),
    ).toBeInTheDocument();
    expect(calls(fetchMock, '/api/categories', 'POST')).toHaveLength(1);
  });

  it('saves only the changed fields of a category', async () => {
    const fetchMock = api();
    renderApp('/settings?section=categories');
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Inquiry' }));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByLabelText('Code')).toBeDisabled();
    const chinese = within(dialog).getByLabelText('Chinese name');
    await userEvent.clear(chinese);
    await userEvent.type(chinese, '产品咨询 ');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));

    expect(
      await screen.findByText('Inquiry was saved to the candidate configuration.'),
    ).toBeInTheDocument();
    expect(calls(fetchMock, '/api/categories/2', 'PATCH')).toEqual([{ name_zh: '产品咨询' }]);
  });

  it('lets Unclassified change its descriptions but not its names', async () => {
    const fetchMock = api();
    renderApp('/settings?section=categories');
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Unclassified' }));

    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('only its descriptions can change');
    expect(within(dialog).getByLabelText('English name')).toBeDisabled();
    expect(within(dialog).getByLabelText('Chinese name')).toBeDisabled();
    const description = within(dialog).getByLabelText('Description (English)');
    await userEvent.clear(description);
    await userEvent.type(description, 'Mail that fits no other category.');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));

    expect(
      await screen.findByText('Unclassified was saved to the candidate configuration.'),
    ).toBeInTheDocument();
    expect(calls(fetchMock, '/api/categories/6', 'PATCH')).toEqual([
      { description_en: 'Mail that fits no other category.' },
    ]);
  });

  it('archives a category after asking, and it stays in use until activation', async () => {
    const fetchMock = api();
    renderApp('/settings?section=categories');
    await userEvent.click(await screen.findByRole('button', { name: 'Archive Inquiry' }));

    const confirm = await screen.findByRole('tooltip');
    expect(confirm).toHaveTextContent('Archive Inquiry?');
    expect(confirm).toHaveTextContent('threads already in it keep it');
    await userEvent.click(within(confirm).getByRole('button', { name: 'Archive' }));

    expect(
      await screen.findByText(
        'Inquiry will be archived when the candidate configuration is activated.',
      ),
    ).toBeInTheDocument();
    expect(calls(fetchMock, '/api/categories/2/archive', 'POST')).toHaveLength(1);
    expect(
      await within(row('Inquiry')).findByText('Archived after activation'),
    ).toBeInTheDocument();
    expect(names().slice(-3)).toEqual(['Inquiry', 'Demo', 'Legacy']);
  });

  it('moves a category and sends the whole order', async () => {
    const fetchMock = api();
    renderApp('/settings?section=categories');
    await userEvent.click(await screen.findByRole('button', { name: 'Move Inquiry down' }));

    await waitFor(() =>
      expect(names().slice(0, 3)).toEqual(['Quote( Extend)', 'Renewal', 'Inquiry']),
    );
    expect(calls(fetchMock, '/api/categories/order', 'PUT')).toEqual([{ ids: [1, 3, 2, 6, 4, 5] }]);
  });

  it('is translated in Chinese', async () => {
    await act(() => i18n.changeLanguage('zh-CN'));
    api({ language: 'zh-CN' });
    renderApp('/settings?section=categories');

    expect(await screen.findByRole('heading', { name: /4 个类别/ })).toBeInTheDocument();
    expect(within(row('Inquiry')).getByText('一般产品咨询。')).toBeInTheDocument();
    expect(within(row('Renewal')).getByText('待激活')).toBeInTheDocument();
    expect(within(row('Legacy')).getByText('已归档')).toBeInTheDocument();
  });

  it('denies viewers access to settings', async () => {
    const fetchMock = api({ role: 'viewer' });
    renderApp('/settings');
    expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([input]) => String(input).startsWith('/api/settings/'))).toBe(
      false,
    );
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
              groups: GROUPS,
              categories: [
                { code: 'inquiry', archived: false },
                { code: 'demo', archived: true },
              ],
              customers: CUSTOMERS,
              include_unassigned: true,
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
    expect(within(daily).getByText('Support')).toBeInTheDocument();
    expect(await within(daily).findByText('Inquiry')).toBeInTheDocument();
    expect(within(daily).getByText('Demo (archived)')).toBeInTheDocument();
    expect(within(daily).getByText('Fabrikam')).toBeInTheDocument();
    expect(within(daily).getByText('Northwind Traders')).toBeInTheDocument();
    expect(within(daily).getByText('Unassigned')).toBeInTheDocument();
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
    await userEvent.click(within(drawer).getByRole('button', { name: 'Add rule' }));
    expect(await within(drawer).findByText('Add at least one address.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/recipient-rules', 'POST')).toEqual([]);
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
        group_ids: [],
        categories: [],
        customer_ids: [],
        include_unassigned: false,
        recipients: ['ops@example.com'],
        language: 'en',
        skip_if_empty: false,
        enabled: true,
      },
    ]);
  });

  it('adds a rule with multiple choices in all three dimensions and an external recipient', async () => {
    const fetchMock = api();
    renderApp('/settings?section=recipients');
    await userEvent.click(await screen.findByRole('button', { name: 'Add rule' }));

    const drawer = within(await screen.findByRole('dialog'));
    const name = drawer.getByLabelText('Name');
    await userEvent.type(name, 'Customer digest');
    const choose = async (field: string, label: string) => {
      const select = drawer.getByRole('combobox', { name: field });
      await userEvent.click(select);
      await userEvent.type(select, label);
      await userEvent.click(
        await screen.findByText(
          (text, element) =>
            !!element?.classList.contains('ant-select-item-option-content') && text === label,
        ),
      );
      await userEvent.click(name);
    };
    await choose('Mail groups', 'Sales');
    await choose('Mail groups', 'Support');
    await choose('Categories', 'Inquiry');
    await choose('Categories', 'Quote( Extend)');
    await choose('Customers', 'Fabrikam');
    await choose('Customers', 'Northwind Traders');
    await choose('Customers', 'Unassigned');
    await userEvent.type(
      drawer.getByRole('combobox', { name: 'Recipients' }),
      'guest@outside.example,',
    );
    await userEvent.click(drawer.getByRole('button', { name: 'Add rule' }));

    expect(await screen.findByText('Customer digest was added.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/recipient-rules', 'POST')).toEqual([
      {
        name: 'Customer digest',
        period: 'daily',
        group_ids: [2, 1],
        categories: ['inquiry', 'quote_extend'],
        customer_ids: [2, 1],
        include_unassigned: true,
        recipients: ['guest@outside.example'],
        language: 'en',
        skip_if_empty: false,
        enabled: true,
      },
    ]);
  });

  it('keeps selected groups, customers and an archived category when editing a rule', async () => {
    const weekly = {
      ...RECIPIENT_RULES[1],
      groups: GROUPS,
      categories: [{ code: 'legacy', archived: true }],
      customers: CUSTOMERS,
      include_unassigned: true,
    };
    const fetchMock = api({
      routes: {
        '/api/settings/recipient-rules': () => jsonResponse([weekly]),
        '/api/settings/recipient-rules/2': (_url, init) =>
          jsonResponse({ ...weekly, ...body(init) }),
      },
    });
    renderApp('/settings?section=recipients');
    await screen.findByText('Support weekly');
    await userEvent.click(within(row('Support weekly')).getByRole('button', { name: /Edit/ }));

    const drawer = await screen.findByRole('dialog');
    expect(drawer).toHaveTextContent('Edit recipient rule');
    expect(await within(drawer).findByText('Legacy (archived)')).toBeInTheDocument();
    expect(
      within(drawer).getByText(
        'This rule references archived categories. You can keep or remove them.',
      ),
    ).toBeInTheDocument();
    await userEvent.click(within(drawer).getByRole('switch', { name: 'Skip when empty' }));
    await userEvent.click(within(drawer).getByRole('button', { name: 'Save' }));

    expect(await screen.findByText('Support weekly was saved.')).toBeInTheDocument();
    expect(calls(fetchMock, '/api/settings/recipient-rules/2', 'PATCH')).toEqual([
      {
        name: 'Support weekly',
        period: 'weekly',
        group_ids: [1, 2],
        categories: ['legacy'],
        customer_ids: [2, 1],
        include_unassigned: true,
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

  it('denies viewers access to settings', async () => {
    const fetchMock = api({ role: 'viewer' });
    renderApp('/settings');
    expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([input]) => String(input).startsWith('/api/settings/'))).toBe(
      false,
    );
  });
});
