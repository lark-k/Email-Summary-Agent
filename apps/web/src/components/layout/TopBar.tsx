import { Breadcrumb, Button, Tooltip } from 'antd';
import { PanelLeftClose, PanelLeftOpen } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useLocation } from 'react-router';

import { findNav } from '@/app/navigation';

import { LanguageSwitch } from './LanguageSwitch';
import { StatusPill } from './StatusPill';
import styles from './TopBar.module.css';
import { UserMenu } from './UserMenu';

interface TopBarProps {
  collapsed: boolean;
  onToggle: () => void;
}

export function TopBar({ collapsed, onToggle }: TopBarProps) {
  const { t } = useTranslation();
  const { pathname } = useLocation();
  const current = findNav(pathname);
  const toggleLabel = collapsed ? t('nav.expand') : t('nav.collapse');
  const Toggle = collapsed ? PanelLeftOpen : PanelLeftClose;

  return (
    <header className={styles.bar}>
      <div className={styles.start}>
        <Tooltip title={toggleLabel} placement="bottom">
          <Button
            type="text"
            className={styles.toggle}
            icon={<Toggle size={18} strokeWidth={1.8} />}
            onClick={onToggle}
            aria-label={toggleLabel}
          />
        </Tooltip>
        <span className={styles.divider} aria-hidden="true" />
        {current && (
          <Breadcrumb
            aria-label={t('nav.breadcrumb')}
            items={[
              { title: t(`nav.sections.${current.section.key}`) },
              { title: t(`nav.${current.item.key}`) },
            ]}
          />
        )}
      </div>
      <div className={styles.end}>
        <StatusPill />
        <LanguageSwitch />
        <span className={styles.divider} aria-hidden="true" />
        <UserMenu />
      </div>
    </header>
  );
}
