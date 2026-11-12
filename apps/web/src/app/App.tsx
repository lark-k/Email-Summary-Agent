import { QueryClientProvider } from '@tanstack/react-query';
import { App as AntApp, ConfigProvider } from 'antd';
import enUS from 'antd/locale/en_US';
import { RouterProvider, createBrowserRouter } from 'react-router';

import type { ErrorReporter } from '@/api/queryClient';
import { createQueryClient } from '@/api/queryClient';

import { ErrorNotifier } from './ErrorNotifier';
import { routes } from './routes';
import { theme } from './theme';

let reporter: ErrorReporter | undefined;
const registerReporter = (report: ErrorReporter | undefined) => {
  reporter = report;
};
const queryClient = createQueryClient(() => reporter);
const router = createBrowserRouter(routes);

export function App() {
  return (
    <ConfigProvider theme={theme} locale={enUS}>
      <AntApp>
        <ErrorNotifier register={registerReporter} />
        <QueryClientProvider client={queryClient}>
          <RouterProvider router={router} />
        </QueryClientProvider>
      </AntApp>
    </ConfigProvider>
  );
}
