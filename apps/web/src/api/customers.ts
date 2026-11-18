import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from './client';
import { digestKeys } from './digests';
import type { MutationOptions } from './settings';
import { threadKeys } from './threads';

export const MAX_CUSTOMER_NAME = 200;
export const MAX_CUSTOMER_RULES = 50;

export interface CustomerItem {
  id: number;
  name: string;
  key_customer: boolean;
  /** Sender domains; a subdomain matches too. Never a free-mail or company domain. */
  domains: string[];
  /** Exact sender addresses, which outrank domains; free-mail addresses are allowed. */
  emails: string[];
  created_at: string;
  updated_at: string;
}

export interface CustomerInput {
  name: string;
  key_customer: boolean;
  domains: string[];
  emails: string[];
}

/** The rules after a change; a field left out stays as stored. */
export type RuleProposal = Partial<Pick<CustomerInput, 'domains' | 'emails'>>;

export interface CustomerRef {
  id: number;
  name: string;
}

/** How a thread got its customer. Unset while the thread is unassigned by the rules. */
export type AssignmentSource = 'manual' | 'email' | 'domain';

export interface ThreadAssignment {
  /** Null when the thread is unassigned. */
  customer: CustomerRef | null;
  source: AssignmentSource | null;
  /** Rules named more than one customer, so the thread stays unassigned until confirmed. */
  conflict: boolean;
  candidates: CustomerRef[];
}

/** A thread whose stored customer would change, as it is and as it would be. */
export interface AffectedThread {
  id: number;
  subject: string | null;
  before: ThreadAssignment;
  after: ThreadAssignment;
}

/** The id a creation preview gives the customer that is not saved yet. */
export const UNSAVED_CUSTOMER = 0;

export const customerKeys = {
  all: ['customers'] as const,
};

/** Every customer by name. */
export function useCustomers() {
  return useQuery({
    queryKey: customerKeys.all,
    queryFn: ({ signal }) => api.get<CustomerItem[]>('/api/customers', { signal }),
    staleTime: 5 * 60_000,
  });
}

function useRefresh({ assignments = false } = {}) {
  const client = useQueryClient();
  return () => {
    const keys = assignments
      ? [customerKeys.all, threadKeys.all, digestKeys.all, ['overview']]
      : [customerKeys.all, threadKeys.all];
    return Promise.all(keys.map((queryKey) => client.invalidateQueries({ queryKey })));
  };
}

/** Saves the name and the key flag only; rules go through a preview and `useReassign`. */
export function useCreateCustomer({ silent }: MutationOptions = {}) {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (customer: Pick<CustomerInput, 'name' | 'key_customer'>) =>
      api.post<CustomerItem>('/api/customers', { ...customer, domains: [], emails: [] }),
    onSuccess: refresh,
    meta: { silent },
  });
}

export function useUpdateCustomer({ silent }: MutationOptions = {}) {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: ({
      id,
      ...changes
    }: Partial<Pick<CustomerInput, 'name' | 'key_customer'>> & { id: number }) =>
      api.patch<CustomerItem>(`/api/customers/${id}`, changes),
    onSuccess: refresh,
    meta: { silent },
  });
}

/** Refused with `customer_has_threads` while a thread is assigned to the customer. */
export function useDeleteCustomer() {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (id: number) => api.delete(`/api/customers/${id}`),
    onSuccess: refresh,
  });
}

/**
 * The threads whose customer would change; nothing is saved. Without an id it previews a
 * new customer, which appears as `UNSAVED_CUSTOMER`.
 */
export function usePreviewRules({ silent }: MutationOptions = {}) {
  return useMutation({
    mutationFn: ({ id, ...proposal }: { id: number | null } & (RuleProposal | CustomerInput)) =>
      api.post<AffectedThread[]>(
        id === null
          ? '/api/customers/reassignment-preview'
          : `/api/customers/${id}/reassignment-preview`,
        proposal,
      ),
    meta: { silent },
  });
}

/** Saves the rules, then moves the threads the preview listed. Manual choices stay. */
export function useReassign({ silent }: MutationOptions = {}) {
  const refresh = useRefresh({ assignments: true });
  return useMutation({
    mutationFn: ({ id, ...proposal }: RuleProposal & { id: number }) =>
      api.post<AffectedThread[]>(`/api/customers/${id}/reassignment`, proposal),
    onSuccess: refresh,
    meta: { silent },
  });
}

/** An admin's choice for one thread; null keeps it unassigned. Later rule changes keep it. */
export function useAssignThread() {
  const refresh = useRefresh({ assignments: true });
  return useMutation({
    mutationFn: ({ threadId, customerId }: { threadId: number; customerId: number | null }) =>
      api.put<ThreadAssignment>(`/api/threads/${threadId}/customer`, { customer_id: customerId }),
    onSuccess: refresh,
  });
}
