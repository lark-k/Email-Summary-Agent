import { Button } from 'antd';
import { ShieldLock } from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { useIsAdmin } from '@/api/session';
import { StatusScreen } from '@/components/StatusScreen';

export function RequireAdmin({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const admin = useIsAdmin();
  return admin ? (
    children
  ) : (
    <StatusScreen
      icon={ShieldLock}
      title={t('forbidden.title')}
      description={t('forbidden.description')}
      actions={
        <Link to="/overview">
          <Button type="primary">{t('notFound.back')}</Button>
        </Link>
      }
    />
  );
}
