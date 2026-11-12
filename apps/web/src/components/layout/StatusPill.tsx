import { Tooltip } from 'antd';
import { useTranslation } from 'react-i18next';

import { useHealth } from '@/api/session';

import styles from './StatusPill.module.css';

type State = 'ok' | 'degraded' | 'offline' | 'checking';

/** API and database health, polled in the background. */
export function StatusPill() {
  const { t } = useTranslation();
  const { data, isError, isPending } = useHealth();

  let state: State = 'checking';
  if (isError) state = 'offline';
  else if (!isPending) state = data.database === 'ok' ? 'ok' : 'degraded';

  const label = {
    ok: t('status.ok'),
    degraded: t('status.database'),
    offline: t('status.offline'),
    checking: t('status.checking'),
  }[state];
  const details = t('status.details', {
    api: state === 'offline' ? t('status.down') : t('status.up'),
    database: state === 'ok' ? t('status.up') : t('status.down'),
  });

  return (
    <Tooltip title={state === 'checking' ? undefined : details} placement="bottom">
      <span className={styles.pill} data-state={state} role="status" aria-live="polite">
        <span className={styles.dot} aria-hidden="true" />
        <span className={styles.label}>{label}</span>
      </span>
    </Tooltip>
  );
}
