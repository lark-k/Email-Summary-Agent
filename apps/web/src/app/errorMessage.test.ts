import i18n from 'i18next';
import { describe, expect, it } from 'vitest';

import { ApiError, NETWORK_ERROR } from '@/api/client';

import { describeError } from './errorMessage';

const t = i18n.t.bind(i18n);

describe('describeError', () => {
  it('explains an unreachable API', () => {
    const error = new ApiError({ status: 0, code: NETWORK_ERROR });
    expect(describeError(error, t)).toBe('The API could not be reached. Check that it is running.');
  });

  it('hides server error codes', () => {
    const error = new ApiError({ status: 500, code: 'internal_error' });
    expect(describeError(error, t)).toBe('The server could not complete the request.');
  });

  it('shows the code of a client error', () => {
    const error = new ApiError({ status: 409, code: 'name_taken' });
    expect(describeError(error, t)).toBe('Error code: name_taken');
  });

  it('treats unknown errors as server errors', () => {
    expect(describeError(new Error('boom'), t)).toBe('The server could not complete the request.');
  });
});
