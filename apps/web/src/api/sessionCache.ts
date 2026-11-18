import type { QueryClient } from '@tanstack/react-query';

/** Drop private data and cancel requests so a previous account cannot repopulate it. */
export function clearPrivateQueries(client: QueryClient) {
  void client.cancelQueries({ queryKey: ['session', 'me'] });
  client.removeQueries({
    predicate: (query) => query.queryKey[0] !== 'health' && query.queryKey[0] !== 'session',
  });
  client.getMutationCache().clear();
}
