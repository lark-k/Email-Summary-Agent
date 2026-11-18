import { MutationCache, QueryCache, QueryClient } from '@tanstack/react-query';

import { isApiError } from './client';
import { clearPrivateQueries } from './sessionCache';
import { sessionKeys } from './session';

declare module '@tanstack/react-query' {
  interface Register {
    queryMeta: { silent?: boolean };
    mutationMeta: { silent?: boolean };
  }
}

export type ErrorReporter = (error: unknown) => void;

const MAX_RETRIES = 2;

/**
 * Failed mutations are reported, and so are failed background refreshes, where the page
 * still shows older data; a first load shows its error in place. A 401 means the session
 * ended, so the signed-in user is cleared instead.
 */
export function createQueryClient(report: () => ErrorReporter | undefined): QueryClient {
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({
      onError: (error, query) => {
        if (isApiError(error) && error.isUnauthorized) {
          clearPrivateQueries(client);
          client.setQueryData(sessionKeys.me, null);
          return;
        }
        if (query.meta?.silent || query.state.data === undefined) return;
        report()?.(error);
      },
    }),
    mutationCache: new MutationCache({
      onError: (error, _variables, _context, mutation) => {
        if (isApiError(error) && error.isUnauthorized) {
          clearPrivateQueries(client);
          client.setQueryData(sessionKeys.me, null);
        }
        if (!mutation.meta?.silent) report()?.(error);
      },
    }),
    defaultOptions: {
      queries: {
        // Retrying a 4xx gives the same answer; only network and server errors are retried.
        retry: (count, error) => count < MAX_RETRIES && (!isApiError(error) || error.isServerSide),
        refetchOnWindowFocus: false,
      },
      mutations: { retry: false },
    },
  });
  return client;
}
