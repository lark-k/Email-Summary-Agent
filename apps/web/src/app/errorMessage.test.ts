import i18n from 'i18next';
import { describe, expect, it } from 'vitest';

import { ApiError, NETWORK_ERROR, UNEXPECTED_RESPONSE } from '@/api/client';

import { describeError } from './errorMessage';

const t = i18n.t.bind(i18n);

describe('describeError', () => {
  it('translates the error code', () => {
    expect(describeError(new ApiError({ status: 403, code: 'forbidden' }), t)).toBe(
      'Only admins can do this.',
    );
    expect(describeError(new ApiError({ status: 0, code: NETWORK_ERROR }), t)).toBe(
      'The API could not be reached. Check that it is running.',
    );
    expect(describeError(new ApiError({ status: 502, code: UNEXPECTED_RESPONSE }), t)).toBe(
      'The server returned an unexpected response.',
    );
  });

  it('prefers a known detail code', () => {
    const conflict = new ApiError({
      status: 409,
      code: 'conflict',
      details: [{ code: 'address_taken' }],
    });
    expect(describeError(conflict, t)).toBe('Another group already uses this address.');

    const invalid = new ApiError({
      status: 422,
      code: 'validation_failed',
      details: [
        { field: 'body.x', code: 'something_new' },
        { field: 'body.email', code: 'invalid_email' },
      ],
    });
    expect(describeError(invalid, t)).toBe('Enter a valid email address.');
  });

  it('falls back to the error code for unknown details', () => {
    const error = new ApiError({
      status: 422,
      code: 'validation_failed',
      details: [{ code: 'something_new' }],
    });
    expect(describeError(error, t)).toBe('Some values are invalid.');
  });

  it('shows unknown client codes and hides unknown server codes', () => {
    expect(describeError(new ApiError({ status: 418, code: 'teapot' }), t)).toBe(
      'The request failed (teapot).',
    );
    expect(describeError(new ApiError({ status: 503, code: 'busy' }), t)).toBe(
      'The server could not complete the request.',
    );
    expect(describeError(new Error('boom'), t)).toBe('The server could not complete the request.');
  });

  it('follows the active language', async () => {
    await i18n.changeLanguage('zh-CN');
    expect(describeError(new ApiError({ status: 403, code: 'forbidden' }), t)).toBe(
      '只有管理员可以执行此操作。',
    );
  });
});
