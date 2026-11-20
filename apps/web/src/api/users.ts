import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from './client';
import { scopeUsersKey } from './scopes';
import type { UserProfile, UserRole } from './session';
import { sessionKeys } from './session';
import { clearPrivateQueries } from './sessionCache';

export interface UserItem extends UserProfile {
  enabled: boolean;
}

interface UserDetails {
  name: string | null;
  role: UserRole;
}

const usersKey = ['users'] as const;

export function useUsers() {
  return useQuery({
    queryKey: usersKey,
    queryFn: ({ signal }) => api.get<UserItem[]>('/api/users', { signal }),
  });
}

export function useCreateUser() {
  const refresh = useRefreshUsers();
  return useMutation({
    mutationFn: async (input: UserDetails & { email: string }) => {
      await api.post<void>('/api/users/validate-email', { email: input.email });
      return api.post<UserItem>('/api/users', input, { query: { create_only: true } });
    },
    onSuccess: refresh,
    meta: { silent: true },
  });
}

export function useUpdateUser(silent = false) {
  const client = useQueryClient();
  const refresh = useRefreshUsers();
  return useMutation({
    mutationFn: ({ id, ...changes }: Partial<UserDetails> & { id: number; enabled?: boolean }) =>
      api.patch<UserItem>(`/api/users/${id}`, changes),
    onSuccess: (user) => {
      const me = client.getQueryData<UserProfile | null>(sessionKeys.me);
      if (me?.id === user.id) {
        if (me.role !== user.role) clearPrivateQueries(client);
        client.setQueryData(sessionKeys.me, { ...me, name: user.name, role: user.role });
      }
      return refresh();
    },
    meta: { silent },
  });
}

function useRefreshUsers() {
  const client = useQueryClient();
  return () =>
    Promise.all(
      [usersKey, scopeUsersKey].map((queryKey) => client.invalidateQueries({ queryKey })),
    );
}
