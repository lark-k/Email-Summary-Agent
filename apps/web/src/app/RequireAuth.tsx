import { Fragment } from 'react';
import { Button } from 'antd';
import { CloudOff } from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Navigate, useLocation } from 'react-router';

import { useMe } from '@/api/session';
import { BrandMark } from '@/components/layout/Brand';
import { StatusScreen } from '@/components/StatusScreen';

import { describeError } from './errorMessage';
import { DATASETS_PATH, LABELING_PATH } from './navigation';
import { loginPath } from './redirect';
import styles from './RequireAuth.module.css';

/** Renders the console for a signed-in user and sends everyone else to the sign-in page. */
export function RequireAuth({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const location = useLocation();
  const { data: me, error, refetch, isFetching } = useMe();

  if (me?.role === 'annotator' && ![LABELING_PATH, DATASETS_PATH].includes(location.pathname)) {
    return <Navigate to={LABELING_PATH} replace />;
  }
  if (me) return <Fragment key={me.id}>{children}</Fragment>;
  if (me === null) return <Navigate to={loginPath(location)} replace />;
  if (error) {
    return (
      <div className={styles.page}>
        <StatusScreen
          icon={CloudOff}
          tone="danger"
          title={t('auth.unavailable.title')}
          description={describeError(error, t)}
          actions={
            <Button type="primary" loading={isFetching} onClick={() => void refetch()}>
              {t('auth.unavailable.retry')}
            </Button>
          }
        />
      </div>
    );
  }
  return (
    <div className={styles.splash} role="status" aria-label={t('auth.loading')}>
      <span className={styles.mark}>
        <BrandMark size={44} />
      </span>
    </div>
  );
}
