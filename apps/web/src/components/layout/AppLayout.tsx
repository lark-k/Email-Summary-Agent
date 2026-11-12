import { Layout } from 'antd';
import { useState } from 'react';
import { Outlet } from 'react-router';

import styles from './AppLayout.module.css';
import { SideNav } from './SideNav';
import { TopBar } from './TopBar';

const COLLAPSED_KEY = 'ui.sider.collapsed';

function storedCollapsed(): boolean {
  try {
    return localStorage.getItem(COLLAPSED_KEY) === '1';
  } catch {
    return false;
  }
}

export function AppLayout() {
  const [collapsed, setCollapsed] = useState(storedCollapsed);

  const update = (next: boolean) => {
    setCollapsed(next);
    try {
      localStorage.setItem(COLLAPSED_KEY, next ? '1' : '0');
    } catch {
      // Private mode: the choice lasts for this visit only.
    }
  };

  return (
    <Layout className={styles.shell}>
      <SideNav collapsed={collapsed} onBreakpoint={(broken) => broken && setCollapsed(true)} />
      <Layout className={styles.main}>
        <TopBar collapsed={collapsed} onToggle={() => update(!collapsed)} />
        <Layout.Content className={styles.content}>
          <div className={styles.container}>
            <Outlet />
          </div>
        </Layout.Content>
      </Layout>
    </Layout>
  );
}
