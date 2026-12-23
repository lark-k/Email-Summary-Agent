import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { QueryKey } from '@tanstack/react-query';

import { api } from './client';
import { configKeys } from './configs';
import type { CustomerRef } from './customers';
import type { DigestLanguage, DigestPeriod } from './digests';
import type { GroupInfo, Priority } from './overview';

export const MAX_RETENTION_DAYS = 3650;
export const MAX_COMPANY_DOMAINS = 50;
export const MAX_RECIPIENTS = 100;
export const MAX_RECIPIENT_RULE_SCOPE = 200;

export const RETENTION_FIELDS = [
  'body_retention_days',
  'eval_retention_days',
  'log_retention_days',
  'audit_retention_days',
] as const;
export type RetentionField = (typeof RETENTION_FIELDS)[number];

export interface GeneralValues extends Record<RetentionField, number> {
  company_domains: string[];
  /** `HH:MM:SS` in `timezone`; daily digests go out every day, weekly ones on Mondays. */
  digest_send_time: string;
}

export type GeneralField = keyof GeneralValues;

export interface GeneralSettings extends GeneralValues {
  timezone: string;
  /** Fields saved in the console; the others come from the environment. */
  saved: GeneralField[];
  /** The environment values, which a reset goes back to. */
  defaults: GeneralValues;
}

/** Fields left out stay as they are; null goes back to the environment value. */
export type GeneralUpdate = { [K in GeneralField]?: GeneralValues[K] | null };

export interface GroupItem {
  id: number;
  address: string;
  /** `List-Id` without angle brackets. */
  list_id: string | null;
  name: string;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface GroupInput {
  address: string;
  /** Null removes the List-Id. */
  list_id: string | null;
  name: string;
  enabled: boolean;
}

export interface CategoryPriority {
  category: string;
  /** The category name, which stays in English in both languages. */
  category_name: string;
  priority: Priority;
}

/** As the API accepts a category code: chosen once, lowercase, digits and underscores. */
export const CATEGORY_CODE = /^[a-z][a-z0-9_]*$/;
export const MAX_CATEGORY_CODE = 64;
export const MAX_CATEGORY_NAME = 100;
export const MAX_CATEGORY_DESCRIPTION = 2000;

/** A category of the working copy, in display order. */
export interface CategoryItem {
  id: number;
  code: string;
  /** The English name, shown in both languages outside the catalog. */
  name: string;
  name_zh: string;
  /** The text the classification prompt uses. */
  description_en: string;
  description_zh: string;
  sort_order: number;
  /** Archived in the working copy; it stays in use until that change is activated. */
  archived: boolean;
  /** In the active configuration, so classification, filters and digests use it now. */
  active: boolean;
  /** Unclassified, which cannot be renamed or archived. */
  reserved: boolean;
}

export interface CategoryInput {
  code: string;
  name: string;
  name_zh: string;
  description_en: string;
  description_zh: string;
}

/** Fields left out stay as they are; the code cannot change. */
export type CategoryUpdate = Partial<Omit<CategoryInput, 'code'>>;

export interface RecipientRuleItem {
  id: number;
  name: string;
  period: DigestPeriod;
  groups: GroupInfo[];
  categories: { code: string; archived: boolean }[];
  customers: CustomerRef[];
  include_unassigned: boolean;
  recipients: string[];
  language: DigestLanguage;
  skip_if_empty: boolean;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface RecipientRuleInput {
  name: string;
  period: DigestPeriod;
  /** A dimension with no selections is unrestricted. Selections across dimensions intersect. */
  group_ids: number[];
  categories: string[];
  customer_ids: number[];
  include_unassigned: boolean;
  recipients: string[];
  language: DigestLanguage;
  skip_if_empty: boolean;
  enabled: boolean;
}

export type FilterAction = 'allow' | 'block';
export type FilterTarget = 'sender' | 'domain' | 'keyword';

/** The lists in display order; keywords can only be blocked. */
export const FILTER_LISTS = [
  { key: 'allow_sender', action: 'allow', target: 'sender' },
  { key: 'allow_domain', action: 'allow', target: 'domain' },
  { key: 'block_sender', action: 'block', target: 'sender' },
  { key: 'block_domain', action: 'block', target: 'domain' },
  { key: 'block_keyword', action: 'block', target: 'keyword' },
] as const satisfies readonly { key: string; action: FilterAction; target: FilterTarget }[];
export type FilterList = (typeof FILTER_LISTS)[number];

export interface FilterItem {
  /** Null for an entry from the environment, which cannot be changed here. */
  id: number | null;
  action: FilterAction;
  target: FilterTarget;
  value: string;
  source: 'console' | 'environment';
  created_at: string | null;
  created_by_id: number | null;
}

export interface FilterInput {
  action: FilterAction;
  target: FilterTarget;
  value: string;
}

export const settingsKeys = {
  classification: ['settings', 'classification'] as const,
  general: ['settings', 'general'] as const,
  groups: ['settings', 'groups'] as const,
  priorities: ['settings', 'priorities'] as const,
  categories: ['settings', 'categories'] as const,
  recipientRules: ['settings', 'recipient-rules'] as const,
  filters: ['settings', 'filters'] as const,
};

/** For mutations used by forms, which show their own field errors. */
export interface MutationOptions {
  silent?: boolean;
}

function useRefresh(...keys: QueryKey[]) {
  const client = useQueryClient();
  return () => Promise.all(keys.map((queryKey) => client.invalidateQueries({ queryKey })));
}

export interface WorkflowModel {
  registered?: boolean;
  provider: 'f94' | 'llm' | 'gliner';
  version: string;
  prompt: string;
  languages: ('zh' | 'en')[];
}
export interface Workflow {
  strategy: 'single' | 'fallback' | 'top3' | 'vote';
  models: WorkflowModel[];
  review: string[];
  thresholds: Record<string, number>;
  probability_thresholds?: Record<string, number>;
  fit_threshold?: number;
  sample_rate?: number;
  renewal_cut?: number;
  specialist_cut?: number;
}
export type Workflows = Record<'platform' | 'license', Workflow>;
export interface WorkflowSettings {
  defaults: Workflows;
  active: Workflows;
  working: Workflows;
}
const workflowPath = '/api/settings/classification';
export function useWorkflows() {
  return useQuery({
    queryKey: settingsKeys.classification,
    queryFn: ({ signal }) => api.get<WorkflowSettings>(workflowPath, { signal }),
  });
}
export function useUpdateWorkflows() {
  const client = useQueryClient();
  const refresh = useRefresh(configKeys.all);
  return useMutation({
    mutationFn: (workflows: Workflows) => api.put<WorkflowSettings>(workflowPath, { workflows }),
    onSuccess: (data) => {
      client.setQueryData(settingsKeys.classification, data);
      return refresh();
    },
  });
}

export function useGeneralSettings() {
  return useQuery({
    queryKey: settingsKeys.general,
    queryFn: ({ signal }) => api.get<GeneralSettings>('/api/settings/general', { signal }),
  });
}

/** Company domains go to the candidate configuration; the send time and retention apply now. */
export function useUpdateGeneral({ silent }: MutationOptions = {}) {
  const client = useQueryClient();
  const refresh = useRefresh(configKeys.all);
  return useMutation({
    mutationFn: (update: GeneralUpdate) =>
      api.patch<GeneralSettings>('/api/settings/general', update),
    onSuccess: (settings) => {
      client.setQueryData(settingsKeys.general, settings);
      return refresh();
    },
    meta: { silent },
  });
}

/** Every registered group, disabled ones too, by address. */
export function useGroups() {
  return useQuery({
    queryKey: settingsKeys.groups,
    queryFn: ({ signal }) => api.get<GroupItem[]>('/api/settings/groups', { signal }),
    staleTime: 5 * 60_000,
  });
}

export function useCreateGroup({ silent }: MutationOptions = {}) {
  const refresh = useRefresh(settingsKeys.groups, configKeys.all);
  return useMutation({
    mutationFn: (group: GroupInput) => api.post<GroupItem>('/api/settings/groups', group),
    onSuccess: refresh,
    meta: { silent },
  });
}

export function useUpdateGroup({ silent }: MutationOptions = {}) {
  const refresh = useRefresh(settingsKeys.groups, configKeys.all);
  return useMutation({
    mutationFn: ({ id, ...changes }: Partial<GroupInput> & { id: number }) =>
      api.patch<GroupItem>(`/api/settings/groups/${id}`, changes),
    onSuccess: refresh,
    meta: { silent },
  });
}

/** Every category in display order with its default priority. */
export function useCategoryPriorities() {
  return useQuery({
    queryKey: settingsKeys.priorities,
    queryFn: ({ signal }) => api.get<CategoryPriority[]>('/api/settings/priorities', { signal }),
    staleTime: 5 * 60_000,
  });
}

/** Shows the new priority at once and puts the previous one back if saving fails. */
export function useUpdatePriority() {
  const client = useQueryClient();
  const refresh = useRefresh(settingsKeys.priorities, configKeys.all);
  return useMutation({
    mutationFn: ({ category, priority }: { category: string; priority: Priority }) =>
      api.put<CategoryPriority>(`/api/settings/priorities/${category}`, { priority }),
    onMutate: async ({ category, priority }) => {
      await client.cancelQueries({ queryKey: settingsKeys.priorities });
      const previous = client.getQueryData<CategoryPriority[]>(settingsKeys.priorities);
      client.setQueryData<CategoryPriority[]>(settingsKeys.priorities, (rows) =>
        rows?.map((row) => (row.category === category ? { ...row, priority } : row)),
      );
      return { previous };
    },
    onError: (_error, _variables, context) => {
      client.setQueryData(settingsKeys.priorities, context?.previous);
    },
    onSettled: refresh,
  });
}

const fetchCategories = ({ signal }: { signal: AbortSignal }) =>
  api.get<CategoryItem[]>('/api/categories', { signal });

/** The working copy of the catalog in display order, archived and not yet active ones too. */
export function useCategories() {
  return useQuery({
    queryKey: settingsKeys.categories,
    queryFn: fetchCategories,
    staleTime: 5 * 60_000,
  });
}

const official = (rows: CategoryItem[]) => rows.filter((row) => row.active);

/**
 * The categories of the active configuration, which filters and annotations may use. A new
 * category appears once it is activated; an archived one stays until that is activated.
 */
export function useOfficialCategories() {
  return useQuery({
    queryKey: settingsKeys.categories,
    queryFn: fetchCategories,
    staleTime: 5 * 60_000,
    select: official,
  });
}

/** A catalog change also changes the priority list and the candidate configuration. */
const CATEGORY_KEYS = [settingsKeys.categories, settingsKeys.priorities, configKeys.all];

export function useCreateCategory({ silent }: MutationOptions = {}) {
  const refresh = useRefresh(...CATEGORY_KEYS);
  return useMutation({
    mutationFn: (category: CategoryInput) => api.post<CategoryItem>('/api/categories', category),
    onSuccess: refresh,
    meta: { silent },
  });
}

export function useUpdateCategory({ silent }: MutationOptions = {}) {
  const refresh = useRefresh(...CATEGORY_KEYS);
  return useMutation({
    mutationFn: ({ id, ...changes }: CategoryUpdate & { id: number }) =>
      api.patch<CategoryItem>(`/api/categories/${id}`, changes),
    onSuccess: refresh,
    meta: { silent },
  });
}

/** Archived in the working copy only; activation takes it out of use. */
export function useArchiveCategory() {
  const refresh = useRefresh(...CATEGORY_KEYS, settingsKeys.recipientRules);
  return useMutation({
    mutationFn: (id: number) => api.post<CategoryItem>(`/api/categories/${id}/archive`),
    onSuccess: refresh,
  });
}

/** Takes every category id in the new order; shows it at once, and the old one if saving fails. */
export function useReorderCategories() {
  const client = useQueryClient();
  const refresh = useRefresh(...CATEGORY_KEYS);
  return useMutation({
    mutationFn: (ids: number[]) => api.put<CategoryItem[]>('/api/categories/order', { ids }),
    onMutate: async (ids) => {
      await client.cancelQueries({ queryKey: settingsKeys.categories });
      const previous = client.getQueryData<CategoryItem[]>(settingsKeys.categories);
      client.setQueryData<CategoryItem[]>(settingsKeys.categories, (rows) => {
        if (!rows) return rows;
        const byId = new Map(rows.map((row) => [row.id, row]));
        return ids.flatMap((id, position) => {
          const row = byId.get(id);
          return row ? [{ ...row, sort_order: position }] : [];
        });
      });
      return { previous };
    },
    onError: (_error, _variables, context) => {
      client.setQueryData(settingsKeys.categories, context?.previous);
    },
    onSettled: refresh,
  });
}

/** Every recipient rule, disabled ones too. */
export function useRecipientRules() {
  return useQuery({
    queryKey: settingsKeys.recipientRules,
    queryFn: ({ signal }) =>
      api.get<RecipientRuleItem[]>('/api/settings/recipient-rules', { signal }),
    staleTime: 5 * 60_000,
  });
}

export function useCreateRecipientRule({ silent }: MutationOptions = {}) {
  const refresh = useRefresh(settingsKeys.recipientRules);
  return useMutation({
    mutationFn: (rule: RecipientRuleInput) =>
      api.post<RecipientRuleItem>('/api/settings/recipient-rules', rule),
    onSuccess: refresh,
    meta: { silent },
  });
}

export function useUpdateRecipientRule({ silent }: MutationOptions = {}) {
  const refresh = useRefresh(settingsKeys.recipientRules);
  return useMutation({
    mutationFn: ({ id, ...changes }: Partial<RecipientRuleInput> & { id: number }) =>
      api.patch<RecipientRuleItem>(`/api/settings/recipient-rules/${id}`, changes),
    onSuccess: refresh,
    meta: { silent },
  });
}

/** Refused with `rule_has_digests` once the rule issued a digest; it can be disabled instead. */
export function useDeleteRecipientRule() {
  const refresh = useRefresh(settingsKeys.recipientRules);
  return useMutation({
    mutationFn: (id: number) => api.delete(`/api/settings/recipient-rules/${id}`),
    onSuccess: refresh,
  });
}

/** Grouped by list; within each, the environment entries come first. */
export function useFilters() {
  return useQuery({
    queryKey: settingsKeys.filters,
    queryFn: ({ signal }) => api.get<FilterItem[]>('/api/settings/filters', { signal }),
  });
}

export function useCreateFilter({ silent }: MutationOptions = {}) {
  const refresh = useRefresh(settingsKeys.filters, configKeys.all);
  return useMutation({
    mutationFn: (entry: FilterInput) => api.post<FilterItem>('/api/settings/filters', entry),
    onSuccess: refresh,
    meta: { silent },
  });
}

export function useUpdateFilter({ silent }: MutationOptions = {}) {
  const refresh = useRefresh(settingsKeys.filters, configKeys.all);
  return useMutation({
    mutationFn: ({ id, value }: { id: number; value: string }) =>
      api.patch<FilterItem>(`/api/settings/filters/${id}`, { value }),
    onSuccess: refresh,
    meta: { silent },
  });
}

export function useDeleteFilter() {
  const refresh = useRefresh(settingsKeys.filters, configKeys.all);
  return useMutation({
    mutationFn: (id: number) => api.delete(`/api/settings/filters/${id}`),
    onSuccess: refresh,
  });
}
