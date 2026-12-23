/**
 * The API client sends JSON or binary uploads with the session cookie.
 *
 * The API answers errors as `{"error": {"code", "details"}}` with codes only; the UI
 * translates them. Anything else (a proxy page, no connection) becomes an `ApiError` too,
 * so callers handle a single shape.
 */

export interface ErrorDetail {
  /** Where the problem is, e.g. `body.recipients.0` or `query.date_to`. */
  field?: string;
  code: string;
}

/** The API could not be reached at all. */
export const NETWORK_ERROR = 'network_error';
/** An error response without the API's error body. */
export const UNEXPECTED_RESPONSE = 'unexpected_response';

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: ErrorDetail[];
  readonly requestId: string | null;

  constructor(init: {
    status: number;
    code: string;
    details?: ErrorDetail[];
    requestId?: string | null;
  }) {
    super(init.code);
    this.name = 'ApiError';
    this.status = init.status;
    this.code = init.code;
    this.details = init.details ?? [];
    this.requestId = init.requestId ?? null;
  }

  get isUnauthorized(): boolean {
    return this.status === 401;
  }

  /** A failure the user cannot fix by changing the request. */
  get isServerSide(): boolean {
    return this.status === 0 || this.status >= 500;
  }
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

/** One page of a paged list. */
export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

type QueryValue = string | number | boolean | null | undefined;
export type Query = Record<string, QueryValue | readonly QueryValue[]>;

export interface RequestOptions {
  query?: Query;
  body?: unknown;
  signal?: AbortSignal;
}

/** `path` with the query string; empty values are left out and arrays repeat the key. */
export function buildUrl(path: string, query?: Query): string {
  if (!query) return path;
  const params = new URLSearchParams();
  for (const [key, raw] of Object.entries(query)) {
    const values: readonly QueryValue[] = Array.isArray(raw) ? raw : [raw as QueryValue];
    for (const value of values) {
      if (value === null || value === undefined || value === '') continue;
      params.append(key, String(value));
    }
  }
  const search = params.toString();
  return search ? `${path}?${search}` : path;
}

async function toApiError(response: Response): Promise<ApiError> {
  const requestId = response.headers.get('X-Request-ID');
  try {
    const body: unknown = await response.json();
    const error = (body as { error?: { code?: unknown; details?: unknown } }).error;
    if (error && typeof error.code === 'string') {
      return new ApiError({
        status: response.status,
        code: error.code,
        details: Array.isArray(error.details) ? (error.details as ErrorDetail[]) : [],
        requestId,
      });
    }
  } catch {
    // Not JSON: fall through to a generic error.
  }
  return new ApiError({ status: response.status, code: UNEXPECTED_RESPONSE, requestId });
}

async function send(method: string, path: string, options: RequestOptions, accept: string) {
  const { query, body, signal } = options;
  const headers: Record<string, string> = { Accept: accept };
  const binary = body instanceof Blob;
  if (body !== undefined)
    headers['Content-Type'] = binary ? 'application/octet-stream' : 'application/json';

  let response: Response;
  try {
    response = await fetch(buildUrl(path, query), {
      method,
      headers,
      body: binary ? body : body === undefined ? undefined : JSON.stringify(body),
      credentials: 'same-origin',
      signal,
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ApiError({ status: 0, code: NETWORK_ERROR });
  }

  if (!response.ok) throw await toApiError(response);
  return response;
}

async function request<T>(method: string, path: string, options: RequestOptions = {}): Promise<T> {
  const response = await send(method, path, options, 'application/json');
  if (response.status === 204) return undefined as T;
  const type = response.headers.get('Content-Type') ?? '';
  return (type.includes('application/json') ? response.json() : response.text()) as Promise<T>;
}

export const api = {
  download: (method: 'GET' | 'POST', path: string, options: RequestOptions) =>
    send(method, path, options, 'application/x-ndjson'),
  get: <T>(path: string, options?: Omit<RequestOptions, 'body'>) =>
    request<T>('GET', path, options),
  post: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    request<T>('POST', path, { ...options, body }),
  put: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    request<T>('PUT', path, { ...options, body }),
  patch: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    request<T>('PATCH', path, { ...options, body }),
  delete: <T = void>(path: string, options?: RequestOptions) => request<T>('DELETE', path, options),
};
