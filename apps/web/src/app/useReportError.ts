import { App as AntApp } from 'antd';
import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';

import { isApiError } from '@/api/client';
import type { ErrorReporter } from '@/api/queryClient';

import { describeError } from './errorMessage';

/** Shows a failed request as a notification; the same request failing again replaces it. */
export function useReportError(): ErrorReporter {
  const { notification } = AntApp.useApp();
  const { t } = useTranslation();
  return useCallback(
    (error) =>
      notification.error({
        key: isApiError(error) ? `${error.status}:${error.code}` : 'unknown',
        title: t('errors.requestFailed'),
        description: describeError(error, t),
        placement: 'bottomRight',
      }),
    [notification, t],
  );
}
