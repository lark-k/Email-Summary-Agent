import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from './client';
import type { UserRole } from './session';

export interface ScopeInput {
  name: string;
  group_ids: number[];
  category_ids: number[];
  customer_ids: number[];
  user_ids: number[];
}

export interface ScopeItem extends ScopeInput {
  id: number;
}
export interface ScopeUser {
  id: number;
  email: string;
  name: string | null;
  role: UserRole;
  enabled: boolean;
}

export const scopeUsersKey = ['scope-users'] as const;

export function useScopes() {
  return useQuery({
    queryKey: ['scopes'],
    queryFn: ({ signal }) => api.get<ScopeItem[]>('/api/scopes', { signal }),
  });
}

export function useScopeUsers() {
  return useQuery({
    queryKey: scopeUsersKey,
    queryFn: ({ signal }) => api.get<ScopeUser[]>('/api/scopes/users', { signal }),
  });
}

export function useSaveScope() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...input }: ScopeInput & { id?: number }) =>
      id === undefined
        ? api.post<ScopeItem>('/api/scopes', input)
        : api.patch<ScopeItem>(`/api/scopes/${id}`, input),
    onSuccess: () => client.invalidateQueries({ queryKey: ['scopes'] }),
    meta: { silent: true },
  });
}

export function useDeleteScope() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api.delete(`/api/scopes/${id}`),
    onSuccess: () => client.invalidateQueries({ queryKey: ['scopes'] }),
  });
}
