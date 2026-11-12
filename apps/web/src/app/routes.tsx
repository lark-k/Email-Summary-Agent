import { Navigate } from 'react-router';
import type { RouteObject } from 'react-router';

import { AppLayout } from '@/components/layout/AppLayout';
import { PlannedPage } from '@/components/PlannedPage';
import { NotFound } from '@/pages/NotFound';
import { RouteError } from '@/pages/RouteError';

import { DEFAULT_PATH, navigation } from './navigation';

const navRoutes: RouteObject[] = navigation.flatMap((section) =>
  section.items.map((item) => ({
    path: item.path.slice(1),
    element: <PlannedPage page={item.key} />,
  })),
);

export const routes: RouteObject[] = [
  {
    path: '/',
    element: <AppLayout />,
    errorElement: <RouteError />,
    children: [
      {
        errorElement: <RouteError />,
        children: [
          { index: true, element: <Navigate to={DEFAULT_PATH} replace /> },
          ...navRoutes,
          { path: 'threads/:threadId', element: <PlannedPage page="threadDetail" /> },
          { path: '*', element: <NotFound /> },
        ],
      },
    ],
  },
];
