import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  annotationKeys,
  LABEL_PAGE_SIZE,
  type ReviewStatus,
  type BusinessLine,
  type ResultCounts,
} from './annotations';
import { api, type Page } from './client';
import { useMe } from './session';

export interface AnnotationBatch {
  id: number;
  name: string;
}

export interface Assignment {
  id: number;
  business_line: BusinessLine | null;
  batch_id: number;
  batch: string;
  thread_id: number;
  subject: string | null;
  assignee_id: number;
  assigned_by_id: number;
  assigned_at: string;
  labeled: boolean;
  reviewed: boolean;
  review_status: ReviewStatus;
}

export interface AssignmentPage extends Page<Assignment> {
  batches: AnnotationBatch[];
  suggested_batch: string | null;
  result_counts: ResultCounts;
  labeled: number;
  reviewed: number;
  next_assignment_id: number | null;
  next_thread_id: number | null;
}

export interface Label {
  is_license: boolean;
  value: string;
  reason: string;
}

interface AssignmentDetail extends Assignment {
  mine: Label | null;
  categories: { code: string; name: string; name_zh: string }[];
  messages: {
    id: number;
    internal_date: string;
    sender_kind: 'customer' | 'internal' | null;
    cleaned_body: string | null;
  }[];
}

export interface Filters {
  business_line?: BusinessLine;
  status?: 'unlabeled' | 'disputed';
  batch_id?: number;
  batch?: string;
  assignee_id?: number;
}

type NewAssignments = (
  { batch?: string; batch_id?: never } | { batch_id: number; batch?: never }
) & {
  assignee_ids: number[];
  thread_ids: number[];
};

interface Transfer {
  assignment_ids: number[];
  assignee_id: number;
}

const root = '/api/annotations/assignments';
const keys = [...annotationKeys.all, 'assignments'] as const;

// Newly transferred tasks must disappear on refocus, including any open mail.
const refresh = { staleTime: 0, gcTime: 0, refetchInterval: 15_000, refetchOnWindowFocus: true };

export function useAssignments(filters: Filters, page: number) {
  const me = useMe().data;
  return useQuery({
    ...refresh,
    queryKey: [...keys, me?.id, me?.role, filters, page],
    queryFn: ({ signal }) =>
      api.get<AssignmentPage>(root, {
        query: { ...filters, page, page_size: LABEL_PAGE_SIZE },
        signal,
      }),
  });
}

export function useAssignment(id: number) {
  const me = useMe().data;
  return useQuery({
    ...refresh,
    queryKey: [...keys, me?.id, 'detail', id],
    queryFn: ({ signal }) => api.get<AssignmentDetail>(`${root}/${id}`, { signal }),
  });
}

export function useAllocate() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: NewAssignments | Transfer) =>
      api.post<{ ids: number[]; batch?: AnnotationBatch }>(
        'assignment_ids' in input ? `${root}/reassign` : root,
        input,
      ),
    onSettled: () => client.invalidateQueries({ queryKey: keys }),
  });
}

export function useRenameBatch() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, name }: AnnotationBatch) =>
      api.patch<AnnotationBatch>(`${root}/batches/${id}`, { name }),
    onSettled: () => client.invalidateQueries({ queryKey: keys }),
  });
}

export function useSubmitAssignment(id: number, onSaved: () => void) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: Label) =>
      api.post<Assignment>(`${root}/${id}/label`, {
        stage: 'classification',
        field: 'business_label',
        ...input,
      }),
    // Invalidate after notifying the caller. Refetching can unmount this task.
    onSuccess: onSaved,
    onSettled: () => client.invalidateQueries({ queryKey: keys }),
  });
}
