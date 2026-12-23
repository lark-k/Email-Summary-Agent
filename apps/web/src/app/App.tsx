import { flushSync } from 'react-dom';
import { RouterProvider, createBrowserRouter } from 'react-router';

import type { ErrorReporter } from '@/api/queryClient';
import { createQueryClient } from '@/api/queryClient';

import { ErrorNotifier } from './ErrorNotifier';
import { Providers } from './Providers';
import { routes } from './routes';

let reporter: ErrorReporter | undefined;
const registerReporter = (report: ErrorReporter | undefined) => {
  reporter = report;
};
const queryClient = createQueryClient(() => reporter);
const router = createBrowserRouter(routes);

export function App() {
  return (
    <Providers queryClient={queryClient}>
      <ErrorNotifier register={registerReporter} />
      <RouterProvider router={router} flushSync={(update) => void flushSync(update)} />
    </Providers>
  );
}
