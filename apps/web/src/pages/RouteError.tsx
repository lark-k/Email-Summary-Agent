import { Button } from 'antd';
import { TriangleAlert } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { isRouteErrorResponse, useRouteError } from 'react-router';

import { isApiError } from '@/api/client';
import { StatusScreen } from '@/components/StatusScreen';

import { NotFound } from './NotFound';
import styles from './RouteError.module.css';

/** Shown in place of a page that threw while rendering or loading. */
export function RouteError() {
  const { t } = useTranslation();
  const error = useRouteError();

  if (isRouteErrorResponse(error) && error.status === 404) {
    return <NotFound />;
  }
  const reference = isApiError(error) ? error.requestId : undefined;

  return (
    <StatusScreen
      icon={TriangleAlert}
      tone="danger"
      title={t('errors.title')}
      description={t('errors.description')}
      actions={
        <Button type="primary" onClick={() => window.location.reload()}>
          {t('errors.retry')}
        </Button>
      }
    >
      {reference && (
        <p className={styles.reference}>
          {t('errors.reference')} <code>{reference}</code>
        </p>
      )}
    </StatusScreen>
  );
}
