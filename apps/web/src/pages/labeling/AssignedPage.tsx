import { App, Button, Empty, Pagination, Spin } from 'antd';
import dayjs from 'dayjs';
import { CircleCheck } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import { LABEL_PAGE_SIZE } from '@/api/annotations';
import {
  type Filters,
  useAssignment,
  useAssignments,
  useSubmitAssignment,
} from '@/api/assignments';
import { PageHeader } from '@/components/PageHeader';
import { Panel, PanelHeader } from '@/components/Panel';
import { useCurrentLanguage } from '@/i18n/useLanguage';

import { AssignmentFilters, AssignmentProgress, ResultSummary } from './AssignmentFilters';
import { LabelForm, Retry, Status } from './LabelForm';
import styles from './LabelingPage.module.css';

export default function AssignedPage() {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const line = params.get('line');
  const status = params.get('status');
  const batchId = Number(params.get('batch_id'));
  const batch_id = Number.isSafeInteger(batchId) && batchId > 0 ? batchId : undefined;
  const business_line = line === 'platform' || line === 'license' ? line : undefined;
  const filters: Filters = {
    business_line,
    status:
      !business_line && (status === 'unlabeled' || status === 'disputed') ? status : undefined,
    batch_id,
    batch: batch_id ? undefined : params.get('batch') || undefined,
  };
  const [page, setPage] = useState(1);
  const [chosen, choose] = useState<number>();
  const tasks = useAssignments(filters, page);
  const data = tasks.data;
  // A transfer can remove the selected row while this page is open.
  const selected = data?.items.find((row) => row.id === chosen);
  const current =
    selected?.id ??
    (page === 1 && !filters.business_line && filters.status !== 'disputed'
      ? data?.next_assignment_id
      : data?.items[0]?.id);
  const go = (target: number) => {
    choose(undefined);
    setPage(target);
  };
  return (
    <>
      <PageHeader title={t('assignments.mine')} description={t('assignments.hint')} />
      <div className={styles.workspace}>
        <Panel index={0} className={styles.list} aria-label={t('assignments.queue')}>
          <AssignmentFilters
            filters={filters}
            batches={data?.batches ?? []}
            onChange={({ business_line, status, batch, batch_id }) => {
              go(1);
              const next = new URLSearchParams();
              if (business_line) next.set('line', business_line);
              if (status) next.set('status', status);
              if (batch) next.set('batch', batch);
              if (batch_id) next.set('batch_id', String(batch_id));
              setParams(next, { replace: true });
            }}
          />
          {data && !tasks.error && (
            <>
              <AssignmentProgress data={data} />
              {!!data.total && <ResultSummary counts={data.result_counts} />}
              {data.next_assignment_id && current !== data.next_assignment_id && (
                <Button onClick={() => go(1)}>{t('assignments.resume')}</Button>
              )}
              <div className={styles.threads}>
                {data.items.map((row) => (
                  <button
                    type="button"
                    key={row.id}
                    className={styles.thread}
                    aria-current={current === row.id}
                    onClick={() => choose(row.id)}
                  >
                    <strong>{row.subject || t('threads.noSubject')}</strong>
                    <span>
                      <span className={styles.batch}>
                        {row.business_line && `${t(`assignments.${row.business_line}`)} · `}
                        {row.batch}
                      </span>
                      <Status status={row.review_status} />
                    </span>
                  </button>
                ))}
              </div>
              {(page > 1 || data.total > LABEL_PAGE_SIZE) && (
                <Pagination
                  simple={{ readOnly: true }}
                  current={page}
                  total={Math.max(data.total, (page - 1) * LABEL_PAGE_SIZE + 1)}
                  pageSize={LABEL_PAGE_SIZE}
                  showSizeChanger={false}
                  onChange={go}
                />
              )}
            </>
          )}
        </Panel>
        {tasks.error ? (
          <Retry error={tasks.error} retry={() => void tasks.refetch()} />
        ) : !data ? (
          <Spin />
        ) : current ? (
          <AssignedConversation key={current} id={current} onSaved={() => go(1)} />
        ) : (
          <Panel index={1}>
            {data.total > 0 && !data.next_assignment_id ? (
              <div className={styles.finished} role="status">
                <CircleCheck size={32} aria-hidden />
                <strong>{t('assignments.done')}</strong>
                <span>{t('assignments.revisit')}</span>
              </div>
            ) : (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={t(
                  filters.batch_id ||
                    filters.batch ||
                    filters.business_line ||
                    filters.status ||
                    page > 1
                    ? 'assignments.noMatches'
                    : 'assignments.empty',
                )}
              >
                {page > 1 && <Button onClick={() => go(1)}>{t('assignments.resume')}</Button>}
              </Empty>
            )}
          </Panel>
        )}
      </div>
    </>
  );
}

function AssignedConversation({ id, onSaved }: { id: number; onSaved: () => void }) {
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
    <div className={styles.content}>
      <Panel index={1} aria-labelledby="mail-subject">
        <PanelHeader
          id="mail-subject"
          title={data.subject || t('threads.noSubject')}
          subtitle={
            data.business_line
              ? `${t(`assignments.${data.business_line}`)} · ${data.batch}`
              : data.batch
          }
          extra={<Status status={data.review_status} />}
        />
        <div className={styles.mail}>
          {data.messages.length === 0 && <p>{t('labeling.noBody')}</p>}
          {data.messages.map((mail) => (
            <article key={mail.id}>
              <div className={styles.meta}>
                <strong>
                  {mail.sender_kind
                    ? t(`senderKinds.${mail.sender_kind}`)
                    : t('threadDetail.unknownSender')}
                </strong>
                <time>{dayjs(mail.internal_date).format(t('threads.formats.dateTime'))}</time>
              </div>
              <p>{mail.cleaned_body || t('labeling.noBody')}</p>
            </article>
          ))}
        </div>
      </Panel>
      <LabelForm
        key={data.mine ? `${data.mine.is_license}-${data.mine.value}` : 'new'}
        category={category}
        mine={data.mine}
        completed={data.labeled}
        pending={submit.isPending}
        onSave={(label) => submit.mutate(label)}
      />
    </div>
  );
}
