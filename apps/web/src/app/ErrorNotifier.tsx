import { App as AntApp } from 'antd';
import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';

import { isApiError } from '@/api/client';
import type { ErrorReporter } from '@/api/queryClient';

import { describeError } from './errorMessage';

interface ErrorNotifierProps {
  register: (report: ErrorReporter | undefined) => void;
}

/** Shows failed requests as notifications; renders nothing. */
export function ErrorNotifier({ register }: ErrorNotifierProps) {
  const { notification } = AntApp.useApp();
  const { t } = useTranslation();

  useEffect(() => {
    register((error) => {
      notification.error({
        key: isApiError(error) ? `${error.status}:${error.code}` : 'unknown',
        title: t('errors.requestFailed'),
        description: describeError(error, t),
        placement: 'bottomRight',
      });
    });
    return () => register(undefined);
  }, [notification, register, t]);

  return null;
}
