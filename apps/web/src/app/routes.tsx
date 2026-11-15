import { Navigate } from 'react-router';
import type { RouteObject } from 'react-router';

import { AppLayout } from '@/components/layout/AppLayout';
import { PlannedPage } from '@/components/PlannedPage';
import { LoginPage } from '@/pages/login/LoginPage';
import { NotFound } from '@/pages/NotFound';
import { OverviewPage } from '@/pages/overview/OverviewPage';
import { RouteError } from '@/pages/RouteError';
import { ThreadDetailPage } from '@/pages/threads/ThreadDetailPage';
import { ThreadsPage } from '@/pages/threads/ThreadsPage';

import type { NavKey } from './navigation';
import { DEFAULT_PATH, navigation } from './navigation';
import { LOGIN_PATH } from './redirect';
import { RequireAuth } from './RequireAuth';

function page(key: NavKey) {
  switch (key) {
    case 'overview':
      return <OverviewPage />;
    case 'threads':
      return <ThreadsPage />;
    default:
      return <PlannedPage page={key} />;
  }
}

const navRoutes: RouteObject[] = navigation.flatMap((section) =>
  section.items.map((item) => ({
    path: item.path.slice(1),
    element: page(item.key),
  })),
);

export const routes: RouteObject[] = [
  { path: LOGIN_PATH, element: <LoginPage />, errorElement: <RouteError /> },
  {
    path: '/',
    element: (
      <RequireAuth>
        <AppLayout />
      </RequireAuth>
    ),
    errorElement: <RouteError />,
    children: [
      {
        errorElement: <RouteError />,
        children: [
          { index: true, element: <Navigate to={DEFAULT_PATH} replace /> },
          ...navRoutes,
          { path: 'threads/:threadId', element: <ThreadDetailPage /> },
          { path: '*', element: <NotFound /> },
        ],
      },
    ],
  },
];
