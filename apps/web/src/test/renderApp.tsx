import { render } from '@testing-library/react';
import { RouterProvider, createMemoryRouter } from 'react-router';

import { createQueryClient } from '@/api/queryClient';
import { Providers } from '@/app/Providers';
import { routes } from '@/app/routes';

/** Renders the console at `path` with the app's query client, without retries. */
export function renderApp(path = '/') {
  const queryClient = createQueryClient(() => undefined);
  const defaults = queryClient.getDefaultOptions();
  queryClient.setDefaultOptions({
    queries: { ...defaults.queries, retry: false },
    mutations: { ...defaults.mutations, retry: false },
  });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const view = render(
    <Providers queryClient={queryClient}>
      <RouterProvider router={router} />
    </Providers>,
  );
  return { ...view, router, queryClient };
}
