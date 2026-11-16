import type { LucideIcon } from 'lucide-react';
import {
  Ban,
  CalendarDays,
  CalendarRange,
  History,
  LayoutDashboard,
  ListChecks,
  MessagesSquare,
  Send,
  Settings,
  Sparkles,
} from 'lucide-react';
import { matchPath } from 'react-router';

export type SectionKey = 'monitor' | 'digests' | 'operations' | 'configure';
export type NavKey =
  | 'overview'
  | 'threads'
  | 'review'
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
      { key: 'review', path: '/review', icon: ListChecks },
    ],
  },
  {
    key: 'digests',
    items: [
      { key: 'dailyDigest', path: '/digests/daily', icon: CalendarDays },
      { key: 'weeklyDigest', path: '/digests/weekly', icon: CalendarRange },
      { key: 'deliveries', path: '/deliveries', icon: Send },
    ],
  },
  {
    key: 'operations',
    items: [
      { key: 'excluded', path: '/excluded', icon: Ban },
      { key: 'jobs', path: '/jobs', icon: History },
    ],
  },
  {
    key: 'configure',
    items: [
      { key: 'optimization', path: '/optimization', icon: Sparkles },
      { key: 'settings', path: '/settings', icon: Settings },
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
