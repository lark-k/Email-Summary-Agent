import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from './client';
import type { GroupInfo } from './overview';
import type { SenderKind } from './threads';

export const MAX_FORWARD_USERS = 200;

export interface ForwardInput {
  message_id: number | null;
  user_ids: number[];
  scope_id: number | null;
  group_id: number | null;
  review: boolean;
}

interface ForwardUser {
  id: number;
  name: string | null;
  email: string;
}

interface ForwardRecipients {
  users: ForwardUser[];
  scopes: { id: number; name: string }[];
  groups: GroupInfo[];
}

export interface ForwardPreview {
  preview_id: string;
  messages: {
    id: number;
    from_address: string | null;
    from_name: string | null;
    sender_kind: SenderKind | null;
    sent_at: string;
    subject: string | null;
    body_text: string | null;
    attachments: { filename: string; content_type: string | null; size: number }[];
  }[];
  recipients: string[];
  subject: string | null;
  text: string | null;
  refusal: string | null;
}

export type ForwardAction = 'approve' | 'reject' | 'retry';

export interface ForwardItem {
  id: number;
  message_id: number | null;
  requester: ForwardUser;
  reviewer: ForwardUser | null;
  target: 'message' | 'thread';
  review_required: boolean;
  status: 'pending_review' | 'sent' | 'rejected' | 'failed';
  subject: string | null;
  error_code: string | null;
  created_at: string;
  reviewed_at: string | null;
  deliveries: {
    id: number;
    recipient: string;
    status: 'pending' | 'sent' | 'failed';
    error_code: string | null;
    sent_at: string | null;
  }[];
}

const forwardKeys = {
  list: (threadId: number) => ['forwards', threadId, 'list'] as const,
  recipients: (threadId: number) => ['forwards', threadId, 'recipients'] as const,
};

const forwardsPath = (threadId: number) => `/api/threads/${threadId}/forwards`;

export function useForwards(threadId: number) {
  return useQuery({
    queryKey: forwardKeys.list(threadId),
    queryFn: ({ signal }) => api.get<ForwardItem[]>(forwardsPath(threadId), { signal }),
    meta: { silent: true },
  });
}

export function useForwardRecipients(threadId: number) {
  return useQuery({
    queryKey: forwardKeys.recipients(threadId),
    queryFn: ({ signal }) =>
      api.get<ForwardRecipients>(`${forwardsPath(threadId)}/recipients`, { signal }),
    meta: { silent: true },
  });
}

export function usePreviewForward(threadId: number) {
  return useMutation({
    mutationFn: (input: ForwardInput) =>
      api.post<ForwardPreview>(`${forwardsPath(threadId)}/preview`, input),
    meta: { silent: true },
  });
}

export function useCreateForward(threadId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ input, preview }: { input: ForwardInput; preview: ForwardPreview }) =>
      api.post<ForwardItem>(forwardsPath(threadId), {
        ...input,
        expected: {
          preview_id: preview.preview_id,
          message_ids: preview.messages.map((message) => message.id),
          recipients: preview.recipients,
        },
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: forwardKeys.list(threadId) }),
    meta: { silent: true },
  });
}

export function useForwardAction(threadId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, action }: { id: number; action: ForwardAction }) =>
      api.post<ForwardItem>(`/api/forwards/${id}/${action}`),
    onSettled: () => client.invalidateQueries({ queryKey: forwardKeys.list(threadId) }),
    meta: { silent: true },
  });
}
