import { Button } from 'antd';
import { ShieldLock } from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { useMe } from '@/api/session';
import { StatusScreen } from '@/components/StatusScreen';

import { canOpen, type NavItem } from './navigation';

export function RequirePage({ item, children }: { item: NavItem; children: ReactNode }) {
  const { t } = useTranslation();
  const me = useMe().data;
  return me && canOpen(item, me.role) ? (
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
