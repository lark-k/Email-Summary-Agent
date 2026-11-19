import type { TFunction } from 'i18next';

import { isApiError } from '@/api/client';
import en from '@/locales/en.json';

type ErrorCode = keyof typeof en.errors.codes;
type DetailCode = keyof typeof en.errors.details;

const isErrorCode = (code: string): code is ErrorCode => Object.hasOwn(en.errors.codes, code);
const isDetailCode = (code: string): code is DetailCode => Object.hasOwn(en.errors.details, code);

/** Stored delivery errors are detail codes without an HTTP response. */
export function describeDetailCode(code: string, t: TFunction): string {
  return isDetailCode(code) ? t(`errors.details.${code}`) : t('errors.unknown', { code });
}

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

export interface FieldError<F extends string> {
  name: F;
  errors: string[];
}

/**
 * The details of a refused save as errors of form fields, for `form.setFields`. A detail
 * names its field as `body.<field>[.<index>]`; a conflict has no field, so `conflicts` says
 * which field each conflict code belongs to. Details of other fields are left out.
 */
export function fieldErrorsOf<F extends string>(
  error: unknown,
  t: TFunction,
  fields: readonly F[],
  conflicts: Partial<Record<string, F>> = {},
): FieldError<F>[] {
  if (!isApiError(error)) return [];
  const byField = new Map<F, Set<string>>();
  for (const detail of error.details) {
    const [location, name] = detail.field?.split('.') ?? [];
    const field =
      location === 'body' && fields.includes(name as F) ? (name as F) : conflicts[detail.code];
    if (!field) continue;
    const message = isDetailCode(detail.code)
      ? t(`errors.details.${detail.code}`)
      : t('errors.codes.validation_failed');
    byField.set(field, (byField.get(field) ?? new Set()).add(message));
  }
  return [...byField].map(([name, messages]) => ({ name, errors: [...messages] }));
}
