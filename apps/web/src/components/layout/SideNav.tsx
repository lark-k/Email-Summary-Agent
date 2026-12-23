import { Layout, Menu, Tooltip } from 'antd';
import type { MenuProps } from 'antd';
import { useTranslation } from 'react-i18next';
import { Link, useLocation } from 'react-router';

import { canOpen, findNav, navigation } from '@/app/navigation';
import { useAuthConfig, useHealth, useMe } from '@/api/session';

import { Brand } from './Brand';
import styles from './SideNav.module.css';

interface SideNavProps {
  collapsed: boolean;
  onBreakpoint: (broken: boolean) => void;
}

export function SideNav({ collapsed, onBreakpoint }: SideNavProps) {
  const { t } = useTranslation();
  const { pathname } = useLocation();
  const me = useMe().data;
  const visible = navigation
    .map((section) => ({
      ...section,
      items: section.items.filter((item) => me && canOpen(item, me.role)),
    }))
    .filter((section) => section.items.length > 0);
  const selected = findNav(pathname)?.item.key;

  const items: MenuProps['items'] = visible.map((section) => ({
    type: 'group',
    key: section.key,
    label: t(`nav.sections.${section.key}`),
    children: section.items.map((item) => {
      const Icon = item.icon;
      return {
        key: item.key,
        icon: <Icon size={16} strokeWidth={1.9} aria-hidden="true" />,
        label: <Link to={item.path}>{t(`nav.${item.key}`)}</Link>,
      };
    }),
  }));

  return (
    <Layout.Sider
      className={styles.sider}
      width="var(--sider-width)"
      collapsedWidth="var(--sider-collapsed-width)"
      collapsed={collapsed}
      breakpoint="lg"
      onBreakpoint={onBreakpoint}
      trigger={null}
      collapsible
    >
      <div className={styles.inner}>
        <div className={styles.brand}>
          <Link to="/" aria-label={t('app.name')}>
            <Brand compact={collapsed} />
          </Link>
        </div>
        <nav className={styles.menu} aria-label={t('nav.main')}>
          <Menu
            mode="inline"
            items={items}
            selectedKeys={selected ? [selected] : []}
            inlineIndent={14}
          />
        </nav>
        <EnvironmentCard collapsed={collapsed} />
      </div>
    </Layout.Sider>
  );
}

function EnvironmentCard({ collapsed }: { collapsed: boolean }) {
  const { t } = useTranslation();
  const { data: config } = useAuthConfig();
  const { data: health } = useHealth();
  const mode = config?.mode ?? 'dev';
  const label = t(`environment.${mode}`);

  if (collapsed) {
    return (
      <div className={styles.envCompact}>
        <Tooltip title={label} placement="right">
          <span className={styles.envDot} data-mode={mode} aria-label={label} />
        </Tooltip>
      </div>
    );
  }
  return (
    <div className={styles.env}>
      <div className={styles.envHead}>
        <span className={styles.envTitle}>{t('environment.title')}</span>
        {health?.version && (
          <span className={styles.envVersion}>
            {t('environment.version', { version: health.version })}
          </span>
        )}
      </div>
      <div className={styles.envMode}>
        <span className={styles.envDot} data-mode={mode} aria-hidden="true" />
        <span className={styles.envLabel}>{label}</span>
      </div>
    </div>
  );
}
