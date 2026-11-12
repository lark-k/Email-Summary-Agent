import { Button } from 'antd';
import { Compass } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';

import { DEFAULT_PATH } from '@/app/navigation';
import { StatusScreen } from '@/components/StatusScreen';

export function NotFound() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  return (
    <StatusScreen
      icon={Compass}
      title={t('notFound.title')}
      description={t('notFound.description')}
      actions={
        <Button type="primary" onClick={() => navigate(DEFAULT_PATH)}>
          {t('notFound.back')}
        </Button>
      }
    />
  );
}
