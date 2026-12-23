import { App, Button, Empty, Spin } from 'antd';
import { CircleCheck } from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import {
  type Filters,
  useAssignment,
  useAssignments,
  useSubmitAssignment,
} from '@/api/assignments';
import { PageHeader } from '@/components/PageHeader';
import { Panel } from '@/components/Panel';
import { useCurrentLanguage } from '@/i18n/useLanguage';
import { DatasetStatsButton } from '@/pages/datasets';

import { AssignmentFilters, AssignmentProgress, ResultSummary } from './AssignmentFilters';
import { Conversation } from './Conversation';
import { currentId, type Cursor } from './cursor';
import { LabelForm, Retry } from './LabelForm';
import styles from './LabelingPage.module.css';
import { Queue, Steps } from './Queue';

function parseFilters(params: URLSearchParams): Filters {
  const line = params.get('line');
  const status = params.get('status');
  const batchId = Number(params.get('batch_id'));
  const batch_id = Number.isSafeInteger(batchId) && batchId > 0 ? batchId : undefined;
  const business_line = line === 'platform' || line === 'license' ? line : undefined;
  return {
    business_line,
    status:
      !business_line && (status === 'unlabeled' || status === 'disputed') ? status : undefined,
    batch_id,
    batch: batch_id ? undefined : params.get('batch') || undefined,
  };
}

function search({ business_line, status, batch, batch_id }: Filters) {
  const params = new URLSearchParams();
  if (business_line) params.set('line', business_line);
  if (status) params.set('status', status);
  if (batch) params.set('batch', batch);
  if (batch_id) params.set('batch_id', String(batch_id));
  return params;
}

function restore(key: string) {
  try {
    const saved = new URLSearchParams(localStorage.getItem(key) ?? '');
    const id = Number(saved.get('id'));
    if (Number.isSafeInteger(id) && id > 0) return { id, filters: parseFilters(saved) };
  } catch {
    // Server progress is still available if browser storage is disabled.
  }
}

const resume: Cursor = { page: 1, anchor: 'next' };

export default function AssignedPage({ userId }: { userId: number }) {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const key = `labeling-position-${userId}`;
  const [saved, setSaved] = useState(() => restore(key));
  const request = parseFilters(params);
  const explicit = search(request).toString();
  const filters = !explicit && saved ? saved.filters : request;
  const [cursor, go] = useState<Cursor>(() =>
    saved && (!explicit || explicit === search(saved.filters).toString())
      ? { page: 1, anchor: saved.id }
      : resume,
  );
  const tasks = useAssignments(filters, cursor.page, { order: 'assigned', anchor: cursor.anchor });
  const data = tasks.data;
  const auto = cursor.anchor && !filters.business_line && filters.status !== 'disputed';
  const current = currentId(
    data,
    cursor,
    auto ? (data?.next_assignment_id ?? undefined) : data?.items[0]?.id,
  );
  const filtered = !!(filters.batch_id || filters.batch || filters.business_line || filters.status);
  const change = (next: Filters) => {
    setSaved(undefined);
    go(resume);
    setParams(search(next), { replace: true });
  };

  // A position is a hint only. The server resolves it within the user's active
  // grants. No subject, message, batch name, label text or draft is stored.
  const position = search({
    ...filters,
    batch: undefined,
    batch_id: filters.batch_id ?? data?.batches.find((b) => b.name === filters.batch)?.id,
  }).toString();
  const ready = !!data && !tasks.error;
  useEffect(() => {
    if (!ready) return;
    try {
      if (current) localStorage.setItem(key, `id=${current}&${position}`);
      else localStorage.removeItem(key);
    } catch {
      // A blocked store must not prevent submitting an assignment.
    }
  }, [key, ready, current, position]);

  return (
    <>
      <PageHeader
        title={t('assignments.mine')}
        description={t('assignments.hint')}
        extra={<DatasetStatsButton />}
      />
      <div className={styles.workspace} data-fill-viewport>
        <Queue
          title={t('assignments.queue')}
          data={tasks.error ? undefined : data}
          go={go}
          current={current}
        >
          <AssignmentFilters filters={filters} batches={data?.batches ?? []} onChange={change} />
          {data && !tasks.error && (
            <>
              <AssignmentProgress data={data} />
              {!!data.total && <ResultSummary counts={data.result_counts} />}
              {data.next_assignment_id && (
                <Button disabled={current === data.next_assignment_id} onClick={() => go(resume)}>
                  {t('assignments.resume')}
                </Button>
              )}
            </>
          )}
        </Queue>
        <Panel index={1} className={styles.detail}>
          {tasks.error ? (
            <Retry error={tasks.error} retry={() => void tasks.refetch()} />
          ) : !data ? (
            <Spin />
          ) : current ? (
            <AssignedConversation
              key={current}
              id={current}
              steps={<Steps data={data} go={go} current={current} />}
              onSaved={() => go(resume)}
            />
          ) : data.total > 0 &&
            !data.next_assignment_id &&
            !filters.business_line &&
            !filters.status ? (
            <div className={styles.finished} role="status">
              <CircleCheck size={32} aria-hidden />
              <strong>{t('assignments.done')}</strong>
              <span>{t('assignments.revisit')}</span>
              {filtered && <Button onClick={() => change({})}>{t('labeling.clearFilters')}</Button>}
            </div>
          ) : (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={t(
                filtered || cursor.page > 1 ? 'assignments.noMatches' : 'assignments.empty',
              )}
            >
              {filtered ? (
                <Button onClick={() => change({})}>{t('labeling.clearFilters')}</Button>
              ) : (
                cursor.page > 1 && (
                  <Button onClick={() => go(resume)}>{t('assignments.resume')}</Button>
                )
              )}
            </Empty>
          )}
        </Panel>
      </div>
    </>
  );
}

function AssignedConversation({
  id,
  onSaved,
  steps,
}: {
  id: number;
  onSaved: () => void;
  steps: ReactNode;
}) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const language = useCurrentLanguage();
  const task = useAssignment(id);
  const submit = useSubmitAssignment(id, () => {
    void message.success(t('labeling.saved'));
    onSaved();
  });
  if (task.error) return <Retry error={task.error} retry={() => void task.refetch()} />;
  const data = task.data;
  if (!data) return <Spin />;
  const category = (code: string) => {
    const item = data.categories.find((option) => option.code === code);
    return (language === 'zh-CN' && item?.name_zh) || item?.name || code;
  };
  return (
    <Conversation
      conversation={data}
      steps={steps}
      batch={data.batch}
      category={category}
      status={data.review_status}
    >
      <LabelForm
        key={JSON.stringify(data.mine)}
        category={category}
        mine={data.mine}
        completed={data.labeled}
        pending={submit.isPending}
        onSave={(label) => submit.mutate(label)}
      />
    </Conversation>
  );
}
