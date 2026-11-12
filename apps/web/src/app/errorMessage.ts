import type { TFunction } from 'i18next';

import { isApiError } from '@/api/client';
import en from '@/locales/en.json';

type ErrorCode = keyof typeof en.errors.codes;
type DetailCode = keyof typeof en.errors.details;

const isErrorCode = (code: string): code is ErrorCode => Object.hasOwn(en.errors.codes, code);
const isDetailCode = (code: string): code is DetailCode => Object.hasOwn(en.errors.details, code);

/**
 * A one-line message for a failed request. A known detail code is the most specific, then
 * the error code; unknown client errors show their code so they can be reported.
 */
export function describeError(error: unknown, t: TFunction): string {
  if (!isApiError(error)) return t('errors.codes.internal_error');
  const detail = error.details.map((item) => item.code).find(isDetailCode);
  if (detail) return t(`errors.details.${detail}`);
  if (isErrorCode(error.code)) return t(`errors.codes.${error.code}`);
  if (error.isServerSide) return t('errors.codes.internal_error');
  return t('errors.unknown', { code: error.code });
}
