import { Button, Tooltip } from 'antd';
import type { ButtonProps } from 'antd';
import { useTranslation } from 'react-i18next';

import { useIsAdmin } from '@/api/session';

/** A button that changes data: viewers see it disabled, with the reason on hover. */
export function AdminButton({ disabled, ...props }: ButtonProps) {
  const { t } = useTranslation();
  const admin = useIsAdmin();
  if (admin) return <Button disabled={disabled} {...props} />;
  return (
    <Tooltip title={t('errors.codes.forbidden')}>
      {/* A disabled button fires no pointer events, so the tooltip listens on a wrapper. */}
      <span style={{ display: 'inline-flex', cursor: 'not-allowed' }}>
        <Button disabled {...props} />
      </span>
    </Tooltip>
  );
}
