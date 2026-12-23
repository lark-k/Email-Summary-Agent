import { Navigate } from 'react-router';
import type { RouteObject } from 'react-router';

import { AppLayout } from '@/components/layout/AppLayout';
import { DatasetsPage } from '@/pages/datasets';
import { DeliveriesPage } from '@/pages/deliveries/DeliveriesPage';
import { DailyDigestPage } from '@/pages/digests/DailyDigestPage';
import { WeeklyDigestPage } from '@/pages/digests/WeeklyDigestPage';
import { ExcludedPage } from '@/pages/excluded/ExcludedPage';
import { JobsPage } from '@/pages/jobs/JobsPage';
import { LabelingPage } from '@/pages/labeling/LabelingPage';
import { LoginPage } from '@/pages/login/LoginPage';
import { NotFound } from '@/pages/NotFound';
import { OptimizationPage } from '@/pages/optimization/OptimizationPage';
import { OverviewPage } from '@/pages/overview/OverviewPage';
import { ReviewPage } from '@/pages/review/ReviewPage';
import { RouteError } from '@/pages/RouteError';
import { SettingsPage } from '@/pages/settings/SettingsPage';
import { ThreadDetailPage } from '@/pages/threads/ThreadDetailPage';
import { ThreadsPage } from '@/pages/threads/ThreadsPage';

import type { NavKey } from './navigation';
import { DEFAULT_PATH, navigation } from './navigation';
import { LOGIN_PATH } from './redirect';
import { RequireAuth } from './RequireAuth';
import { RequirePage } from './RequirePage';

function page(key: NavKey) {
  switch (key) {
    case 'overview':
      return <OverviewPage />;
    case 'threads':
      return <ThreadsPage />;
    case 'dailyDigest':
      return <DailyDigestPage />;
    case 'weeklyDigest':
      return <WeeklyDigestPage />;
    case 'deliveries':
      return <DeliveriesPage />;
    case 'excluded':
      return <ExcludedPage />;
    case 'jobs':
      return <JobsPage />;
    case 'labeling':
      return <LabelingPage />;
    case 'datasets':
      return <DatasetsPage />;
    case 'review':
      return <ReviewPage />;
    case 'optimization':
      return <OptimizationPage />;
    case 'settings':
      return <SettingsPage />;
  }
}

const navRoutes: RouteObject[] = navigation.flatMap((section) =>
  section.items.map((item) => ({
    path: item.path.slice(1),
    element: <RequirePage item={item}>{page(item.key)}</RequirePage>,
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
