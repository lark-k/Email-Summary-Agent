import { describe, expect, it, vi } from 'vitest';

import { jsonResponse, mockFetch } from '@/test/fetch';

import { ApiError, NETWORK_ERROR, UNEXPECTED_RESPONSE, api, buildUrl, isApiError } from './client';

describe('buildUrl', () => {
  it('returns the path without a query', () => {
    expect(buildUrl('/api/threads')).toBe('/api/threads');
    expect(buildUrl('/api/threads', {})).toBe('/api/threads');
  });

  it('skips empty values and repeats array keys', () => {
    const url = buildUrl('/api/threads', {
      page: 2,
      group: '',
      status: null,
      priority: undefined,
      category: ['quote', 'complaint'],
      unread: false,
    });
    expect(url).toBe('/api/threads?page=2&category=quote&category=complaint&unread=false');
  });
});

describe('api', () => {
  it('sends JSON with the session cookie and parses the answer', async () => {
    const fetchMock = mockFetch({
      '/api/things': (_url, init) => jsonResponse({ echo: JSON.parse(String(init.body)) }, 201),
    });

    const result = await api.post<{ echo: unknown }>('/api/things', { name: 'a' });

    expect(result).toEqual({ echo: { name: 'a' } });
    const [, init] = fetchMock.mock.calls[0]!;
    expect(init).toMatchObject({ method: 'POST', credentials: 'same-origin' });
    expect(init?.headers).toMatchObject({ 'Content-Type': 'application/json' });
  });

  it('omits the body and content type on GET', async () => {
    const fetchMock = mockFetch({ '/api/me': () => jsonResponse({ id: 1 }) });

    await api.get('/api/me', { query: { page: 1 } });

    const [input, init] = fetchMock.mock.calls[0]!;
    expect(String(input)).toBe('/api/me?page=1');
    expect(init?.body).toBeUndefined();
    expect(init?.headers).not.toHaveProperty('Content-Type');
  });

  it('returns undefined for 204', async () => {
    mockFetch({ '/api/auth/logout': () => new Response(null, { status: 204 }) });
    await expect(api.post('/api/auth/logout')).resolves.toBeUndefined();
  });

  it('turns the API error body into an ApiError', async () => {
    mockFetch({
      '/api/settings/general': () =>
        jsonResponse(
          { error: { code: 'validation_error', details: [{ field: 'body.x', code: 'missing' }] } },
          422,
          { 'X-Request-ID': 'req-1' },
        ),
    });

    const error = await api.put('/api/settings/general', {}).catch((e: unknown) => e);

    expect(isApiError(error)).toBe(true);
    expect(error).toMatchObject({
      status: 422,
      code: 'validation_error',
      details: [{ field: 'body.x', code: 'missing' }],
      requestId: 'req-1',
      isUnauthorized: false,
      isServerSide: false,
    });
  });

  it('marks an error without the API body as unexpected', async () => {
    mockFetch({
      '/api/me': () => new Response('<html>Bad gateway</html>', { status: 502 }),
    });

    const error = await api.get('/api/me').catch((e: unknown) => e);

    expect(error).toMatchObject({ status: 502, code: UNEXPECTED_RESPONSE, isServerSide: true });
  });

  it('reports an unreachable API as a network error', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));

    const error = await api.get('/api/me').catch((e: unknown) => e);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 0, code: NETWORK_ERROR, isServerSide: true });
  });

  it('rethrows an aborted request as is', async () => {
    const controller = new AbortController();
    const abort = new DOMException('Aborted', 'AbortError');
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(abort));
    controller.abort();

    await expect(api.get('/api/me', { signal: controller.signal })).rejects.toBe(abort);
  });

  it('flags 401 as unauthorized', () => {
    expect(new ApiError({ status: 401, code: 'not_authenticated' }).isUnauthorized).toBe(true);
  });
});
