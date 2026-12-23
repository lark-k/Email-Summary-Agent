import type { LucideIcon } from 'lucide-react';
import {
  Ban,
  CalendarDays,
  CalendarRange,
  Database,
  History,
  LayoutDashboard,
  ListChecks,
  Tags,
  MessagesSquare,
  Send,
  Settings,
  Sparkles,
} from 'lucide-react';
import { matchPath } from 'react-router';

import type { UserRole } from '@/api/session';

export const LABELING_PATH = '/annotations';
export const DATASETS_PATH = '/datasets';

export type SectionKey = 'monitor' | 'digests' | 'operations' | 'configure';
export type NavKey =
  | 'overview'
  | 'threads'
  | 'review'
  | 'labeling'
  | 'datasets'
  | 'dailyDigest'
  | 'weeklyDigest'
  | 'deliveries'
  | 'excluded'
  | 'jobs'
  | 'optimization'
  | 'settings';

export interface NavItem {
  key: NavKey;
  path: string;
  icon: LucideIcon;
  roles?: UserRole[];
}

export function canOpen(item: NavItem, role: UserRole) {
  return item.roles ? item.roles.includes(role) : role === 'admin' || role === 'viewer';
}

export interface NavSection {
  key: SectionKey;
  items: NavItem[];
}

export const navigation: NavSection[] = [
  {
    key: 'monitor',
    items: [
      { key: 'overview', path: '/overview', icon: LayoutDashboard },
      { key: 'threads', path: '/threads', icon: MessagesSquare },
      { roles: ['admin'], key: 'review', path: '/review', icon: ListChecks },
      { roles: ['admin', 'annotator'], key: 'labeling', path: LABELING_PATH, icon: Tags },
      { roles: ['admin', 'annotator'], key: 'datasets', path: DATASETS_PATH, icon: Database },
    ],
  },
  {
    key: 'digests',
    items: [
      { key: 'dailyDigest', path: '/digests/daily', icon: CalendarDays },
      { key: 'weeklyDigest', path: '/digests/weekly', icon: CalendarRange },
      { roles: ['admin'], key: 'deliveries', path: '/deliveries', icon: Send },
    ],
  },
  {
    key: 'operations',
    items: [
      { roles: ['admin'], key: 'excluded', path: '/excluded', icon: Ban },
      { roles: ['admin'], key: 'jobs', path: '/jobs', icon: History },
    ],
  },
  {
    key: 'configure',
    items: [
      { roles: ['admin'], key: 'optimization', path: '/optimization', icon: Sparkles },
      { roles: ['admin'], key: 'settings', path: '/settings', icon: Settings },
    ],
  },
];

export const DEFAULT_PATH = '/overview';

/** The section and item a location belongs to; nested pages belong to their list. */
export function findNav(pathname: string): { section: NavSection; item: NavItem } | null {
  for (const section of navigation) {
    for (const item of section.items) {
      if (matchPath({ path: item.path, end: false }, pathname)) return { section, item };
    }
  }
  return null;
}
