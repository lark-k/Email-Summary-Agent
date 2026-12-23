import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { Language } from '@/i18n';

import { api, isApiError } from './client';
import { clearPrivateQueries } from './sessionCache';

export type UserRole = 'admin' | 'viewer' | 'annotator';

export interface UserProfile {
  id: number;
  email: string;
  name: string | null;
  role: UserRole;
  language: Language;
}

export interface AuthConfig {
  mode: 'dev' | 'google';
}

export interface Health {
  status: 'ok' | 'unavailable';
  version: string;
  database: 'ok' | 'unavailable';
}

export const sessionKeys = {
  me: ['session', 'me'] as const,
  authConfig: ['session', 'auth-config'] as const,
  health: ['health'] as const,
};

/** The signed-in user, or null without a session. */
export function useMe() {
  return useQuery({
    queryKey: sessionKeys.me,
    queryFn: async ({ signal }) => {
      try {
        return await api.get<UserProfile>('/api/me', { signal });
      } catch (error) {
        if (isApiError(error) && error.isUnauthorized) return null;
        throw error;
      }
    },
    staleTime: 5 * 60_000,
  });
}

/** Whether the signed-in user may administer the console. */
export function useIsAdmin(): boolean {
  return useMe().data?.role === 'admin';
}

export function useAuthConfig() {
  return useQuery({
    queryKey: sessionKeys.authConfig,
    queryFn: ({ signal }) => api.get<AuthConfig>('/api/auth/config', { signal }),
    staleTime: Infinity,
  });
}

/** API and database health; a 503 still carries the body, so it is read, not thrown. */
export function useHealth() {
  return useQuery({
    queryKey: sessionKeys.health,
    queryFn: async ({ signal }) => {
      try {
        return await api.get<Health>('/health', { signal });
      } catch (error) {
        if (isApiError(error) && error.status === 503) {
          return { status: 'unavailable', version: '', database: 'unavailable' } satisfies Health;
        }
        throw error;
      }
    },
    refetchInterval: 30_000,
    retry: false,
    meta: { silent: true },
  });
}

/** Saves the console language in the signed-in user's profile. */
export function useSaveLanguage() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (language: Language) => api.patch<UserProfile>('/api/me', { language }),
    onSuccess: (profile) => {
      if (client.getQueryData<UserProfile | null>(sessionKeys.me)?.id === profile.id) {
        client.setQueryData(sessionKeys.me, profile);
      }
    },
  });
}

/** Developer sign-in by email; the error is shown on the form, not as a notification. */
export function useSignIn() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (email: string) => {
      clearPrivateQueries(client);
      return api.post<UserProfile>('/api/auth/login', { email });
    },
    onSuccess: (profile) => {
      clearPrivateQueries(client);
      client.setQueryData(sessionKeys.me, profile);
    },
    meta: { silent: true },
  });
}

export function useSignOut() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<void>('/api/auth/logout'),
    onSuccess: () => {
      clearPrivateQueries(client);
      client.setQueryData(sessionKeys.me, null);
    },
  });
}
