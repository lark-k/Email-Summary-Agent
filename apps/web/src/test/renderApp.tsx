import { render } from '@testing-library/react';
import { flushSync } from 'react-dom';
import { RouterProvider, createMemoryRouter } from 'react-router';

import type { ErrorReporter } from '@/api/queryClient';
import { createQueryClient } from '@/api/queryClient';
import { ErrorNotifier } from '@/app/ErrorNotifier';
import { Providers } from '@/app/Providers';
import { routes } from '@/app/routes';

/**
 * Renders the console at `path` with the app's query client, without retries. Failed
 * requests are shown as notifications, as in the app.
 */
export function renderApp(path = '/') {
  let reporter: ErrorReporter | undefined;
  const queryClient = createQueryClient(() => reporter);
  const defaults = queryClient.getDefaultOptions();
  queryClient.setDefaultOptions({
    queries: { ...defaults.queries, retry: false },
    mutations: { ...defaults.mutations, retry: false },
  });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const view = render(
    <Providers queryClient={queryClient}>
      <ErrorNotifier
        register={(report) => {
          reporter = report;
        }}
      />
      <RouterProvider router={router} flushSync={(update) => void flushSync(update)} />
    </Providers>,
  );
  return { ...view, router, queryClient };
}
