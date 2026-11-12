import type { TFunction } from 'i18next';

import { NETWORK_ERROR, isApiError } from '@/api/client';

/** A one-line message for a failed request. */
export function describeError(error: unknown, t: TFunction): string {
  if (!isApiError(error)) return t('errors.server');
  if (error.code === NETWORK_ERROR) return t('errors.network');
  if (error.isServerSide) return t('errors.server');
  return t('errors.code', { code: error.code });
}
