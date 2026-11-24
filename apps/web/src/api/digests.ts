import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { Page } from './client';
import { api } from './client';
import type { CustomerRef } from './customers';
import type { CategoryCount, CustomerFilter, Priority } from './overview';
import { customerQuery } from './overview';
import type { ThreadStatus } from './threads';

export type DigestPeriod = 'daily' | 'weekly';
export type DigestStatus = 'draft' | 'finalized' | 'sent' | 'failed';
export type DeliveryStatus = 'pending' | 'sent' | 'failed' | 'bounced';
export type DigestLanguage = 'en' | 'zh-CN';

export const DIGEST_PERIODS: readonly DigestPeriod[] = ['daily', 'weekly'];
export const DIGEST_STATUSES: readonly DigestStatus[] = ['draft', 'finalized', 'sent', 'failed'];

/** A group as digests show it: by address, with the name it had when the digest was built. */
export interface GroupRef {
  address: string;
  name: string;
}

/** One thread of a digest; the same fields the email lists. */
export interface DigestItem {
  thread_id: number;
  priority: Priority;
  category: string;
  customer: string | null;
  subject: string | null;
  summary_en: string | null;
  summary_zh: string | null;
  /** Omitted from the email and the page when blank. */
  ask: string | null;
  /** The assigned customer is a key customer. Unassigned threads are not. */
  key_customer: boolean;
  status: ThreadStatus;
  groups: GroupRef[];
  /** The latest kept customer mail in the period the item is listed for. */
  last_customer_message_at: string;
  /** Not classified yet; listed as unclassified. */
  pending: boolean;
  effective_config_id: number | null;
  effective_config_hash: string | null;
}

export interface ExcludedCounts {
  marketing: number;
  system_notifications: number;
}

/** What a digest covers; null on a side means all. */
export interface DigestScope {
  group: GroupRef | null;
  category: string | null;
  /** Null with `unassigned` set means the threads without a customer. */
  customer: CustomerRef | null;
  unassigned: boolean;
}

export interface CategorySection {
  category: string;
  name: string;
  items: DigestItem[];
}

export interface PrioritySection {
  priority: Priority;
  categories: CategorySection[];
}

export interface DailyDigest {
  business_date: string;
  timezone: string;
  period_start: string;
  period_end: string;
  scope: DigestScope;
  /** Non-empty priorities only, high first. */
  sections: PrioritySection[];
  /** Every category in sort order, including zeros; never narrowed by priority. */
  category_counts: CategoryCount[];
  excluded: ExcludedCounts;
  total: number;
  /** Mail of earlier days synced after their digest was finalized; not in `total`. */
  late: DigestItem[];
}

export interface CategoryTrend extends CategoryCount {
  /** Threads of the category in the week before. */
  previous: number;
}

export interface WeeklyDigest {
  /** Monday and Sunday of the week. */
  week_start: string;
  week_end: string;
  timezone: string;
  period_start: string;
  period_end: string;
  scope: DigestScope;
  category_counts: CategoryTrend[];
  total: number;
  previous_total: number;
  excluded: ExcludedCounts;
  /** High-priority threads still waiting for a reply at the end of the week. */
  unreplied_high: DigestItem[];
  late: DigestItem[];
}

interface ScopeParams {
  groupId?: number;
  category?: string;
  customer?: CustomerFilter;
  /** Narrows the listed threads only; the counts stay those of the scope, as in the email. */
  priorities?: readonly Priority[];
}

export interface DailyParams extends ScopeParams {
  /** Without a date the API uses the previous business day. */
  date?: string;
}

export interface WeeklyParams extends ScopeParams {
  /** A Monday; without one the API uses last week. */
  week?: string;
}

export interface RuleRef {
  id: number;
  name: string;
}

export interface DeliveryInfo {
  id: number;
  recipient: string;
  status: DeliveryStatus;
  attempts: number;
  /** Accepted by the provider, which is not proof of arrival. */
  provider_message_id: string | null;
  error_code: string | null;
  error_detail: string | null;
  sent_at: string | null;
  updated_at: string;
}

export interface DigestIssue {
  id: number;
  rule: RuleRef;
  period: DigestPeriod;
  /** The day of a daily digest, the Monday of a weekly one. */
  business_date: string;
  period_start: string;
  period_end: string;
  revision: number;
  status: DigestStatus;
  language: DigestLanguage;
  subject: string | null;
  finalized_at: string | null;
  sent_at: string | null;
  error_code: string | null;
  effective_config_id: number | null;
  effective_config_hash: string | null;
  deliveries: DeliveryInfo[];
}

export interface DigestIssueDetail extends DigestIssue {
  rule_snapshot: Record<string, unknown> | null;
  content: Record<string, unknown> | null;
  body_html: string | null;
  body_text: string | null;
}

export interface DigestIssueParams {
  period?: DigestPeriod;
  ruleId?: number;
  statuses?: readonly DigestStatus[];
  /** First local days covered, both included. */
  dateFrom?: string;
  dateTo?: string;
  page?: number;
  pageSize?: number;
}

export const digestKeys = {
  all: ['digests'] as const,
  daily: (params: DailyParams) => ['digests', 'daily', params] as const,
  weekly: (params: WeeklyParams) => ['digests', 'weekly', params] as const,
  issues: (params: DigestIssueParams) => ['digests', 'issues', params] as const,
  issue: (id: number) => ['digests', 'issue', id] as const,
};

const scopeQuery = (params: ScopeParams) => ({
  group_id: params.groupId,
  category: params.category,
  ...customerQuery(params.customer),
  priority: params.priorities,
});

/** A day's digest as the email lists it; the previous day stays on screen while another loads. */
export function useDailyDigest(params: DailyParams) {
  return useQuery({
    queryKey: digestKeys.daily(params),
    queryFn: ({ signal }) =>
      api.get<DailyDigest>('/api/digests/daily', {
        query: { date: params.date, ...scopeQuery(params) },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}

export function useWeeklyDigest(params: WeeklyParams) {
  return useQuery({
    queryKey: digestKeys.weekly(params),
    queryFn: ({ signal }) =>
      api.get<WeeklyDigest>('/api/digests/weekly', {
        query: { week: params.week, ...scopeQuery(params) },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}

/** Issued digests with every delivery, newest period first. */
export function useDigestIssues(params: DigestIssueParams) {
  return useQuery({
    queryKey: digestKeys.issues(params),
    queryFn: ({ signal }) =>
      api.get<Page<DigestIssue>>('/api/digests', {
        query: {
          period: params.period,
          rule_id: params.ruleId,
          status: params.statuses,
          date_from: params.dateFrom,
          date_to: params.dateTo,
          page: params.page,
          page_size: params.pageSize,
        },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}

/** An issued digest with the email as it was sent. */
export function useDigestIssue(id: number | undefined) {
  return useQuery({
    queryKey: digestKeys.issue(id ?? 0),
    queryFn: ({ signal }) => api.get<DigestIssueDetail>(`/api/digests/${id}`, { signal }),
    enabled: id !== undefined,
  });
}

/** Finalizes the next revision of a sent or failed digest; the worker delivers it. */
export function useResendDigest() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api.post<DigestIssue>(`/api/digests/${id}/resend`),
    onSuccess: () => client.invalidateQueries({ queryKey: digestKeys.all }),
  });
}
