import { QueryClient } from '@tanstack/react-query';
import { describe, expect, it } from 'vitest';

import { clearPrivateQueries } from './sessionCache';

describe('private session cache', () => {
  it('removes mail and settings and aborts requests that could restore the old account', async () => {
    const client = new QueryClient();
    client.setQueryData(['overview'], { total: 500 });
    client.setQueryData(['threads', 7], { body: 'Private mail' });
    client.setQueryData(['settings', 'groups'], [{ name: 'Sales' }]);
    client.setQueryData(['health'], { status: 'ok' });
    let aborted = false;
    const pending = client
      .fetchQuery({
        queryKey: ['threads', 9],
        queryFn: ({ signal }) => {
          signal.addEventListener('abort', () => {
            aborted = true;
          });
          return new Promise(() => {});
        },
      })
      .catch(() => undefined);
    clearPrivateQueries(client);
    await pending;
    expect(aborted).toBe(true);
    expect(client.getQueryData(['overview'])).toBeUndefined();
    expect(client.getQueryData(['threads', 7])).toBeUndefined();
    expect(client.getQueryData(['settings', 'groups'])).toBeUndefined();
    expect(client.getQueryData(['health'])).toEqual({ status: 'ok' });
  });
});
