import type { FormInstance } from 'antd';
import { useTranslation } from 'react-i18next';

import { fieldErrorsOf } from '@/app/errorMessage';
import { useReportError } from '@/app/useReportError';

/**
 * Handles a refused save of a form: errors that name a field show under it, anything else
 * is reported as a notification. The mutation should be silent so it is not reported twice.
 */
export function useSaveErrors<F extends string>(
  form: FormInstance,
  fields: readonly F[],
  conflicts: Partial<Record<string, F>> = {},
) {
  const { t } = useTranslation();
  const report = useReportError();
  return (error: unknown) => {
    const errors = fieldErrorsOf(error, t, fields, conflicts);
    if (errors.length > 0) form.setFields(errors);
    else report(error);
  };
}
