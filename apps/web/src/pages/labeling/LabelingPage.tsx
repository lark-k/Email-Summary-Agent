import { Alert, App, Button, Empty, Input, Pagination, Popconfirm, Spin, Tag } from 'antd';
import dayjs from 'dayjs';
import { lazy, Suspense, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';

import type { AnnotationItem } from '@/api/annotations';
import {
  LABEL_PAGE_SIZE,
  useAdjudicateAnnotation,
  useAnnotate,
  useAnnotations,
  useLabelThreads,
  useRevokeAnnotation,
} from '@/api/annotations';
import { useMe } from '@/api/session';
import type { LicenseIntent } from '@/api/threads';
import { useThread } from '@/api/threads';
import { useReportError } from '@/app/useReportError';
import { PageHeader } from '@/components/PageHeader';
import { Panel, PanelHeader } from '@/components/Panel';
import { useCategoryName } from '@/i18n/useCategoryName';

import { ConversationFilters, ResultSummary, type ThreadFilters } from './AssignmentFilters';
import { LabelForm, Retry, Status } from './LabelForm';
import styles from './LabelingPage.module.css';

const AssignedPage = lazy(() => import('./AssignedPage'));
const AssignmentManager = lazy(() => import('./AssignmentManager'));

export function LabelingPage() {
  const { t } = useTranslation();
  const me = useMe().data;
  const [params, setParams] = useSearchParams();
  if (me?.role === 'annotator')
    return (
      <Suspense fallback={<Spin />}>
        <AssignedPage />
      </Suspense>
    );
  const managing = params.get('view') === 'assignments';
  return (
    <>
      <PageHeader
        title={t('labeling.title')}
        description={t(managing ? 'assignments.description' : 'labeling.description')}
        extra={
          <Button onClick={() => setParams(managing ? {} : { view: 'assignments' })}>
            {t(managing ? 'assignments.back' : 'assignments.manage')}
          </Button>
        }
      />
      {managing ? (
        <Suspense fallback={<Spin />}>
          <AssignmentManager />
        </Suspense>
      ) : (
        <AdminLabeling />
      )}
    </>
  );
}

function AdminLabeling() {
  const { t } = useTranslation();
  const [q, setQuery] = useState('');
  const [page, setPage] = useState(1);
  const [filters, setFilters] = useState<ThreadFilters>({});
  const [chosen, choose] = useState<number>();
  const threads = useLabelThreads(q, filters.status, page, filters.business_line);
  const current = chosen ?? threads.data?.items[0]?.id;
  const go = (next: number) => {
    choose(undefined);
    setPage(next);
  };
  return (
    <div className={styles.workspace}>
      <Panel index={0} className={styles.list} aria-label={t('labeling.threads')}>
        <Input.Search
          allowClear
          maxLength={200}
          aria-label={t('labeling.search')}
          placeholder={t('labeling.search')}
          onSearch={(text) => {
            setQuery(text.trim());
            go(1);
          }}
        />
        <ConversationFilters
          filters={filters}
          onChange={(next) => {
            setFilters(next);
            go(1);
          }}
        />
        {threads.data && <ResultSummary counts={threads.data.result_counts} />}
        {threads.error ? (
          <Retry error={threads.error} retry={() => void threads.refetch()} />
        ) : threads.isPending ? (
          <Spin />
        ) : threads.data.items.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('labeling.empty')} />
        ) : (
          <div className={styles.threads}>
            {threads.data.items.map((row) => (
              <button
                key={row.id}
                aria-current={current === row.id}
                className={styles.thread}
                onClick={() => choose(row.id)}
              >
                <strong>{row.subject || t('threads.noSubject')}</strong>
                <span>
                  <Status status={row.review_status} />
                  {row.business_line && <span>{t(`assignments.${row.business_line}`)}</span>}
                  {row.last_customer_message_at &&
                    dayjs(row.last_customer_message_at).format('YYYY-MM-DD')}
                </span>
              </button>
            ))}
          </div>
        )}
        {threads.data && (page > 1 || threads.data.total > LABEL_PAGE_SIZE) && (
          <Pagination
            simple={{ readOnly: true }}
            current={page}
            total={Math.max(threads.data.total, (page - 1) * LABEL_PAGE_SIZE + 1)}
            pageSize={LABEL_PAGE_SIZE}
            showSizeChanger={false}
            onChange={go}
          />
        )}
      </Panel>
      {current && <Conversation key={current} id={current} onEdit={() => choose(current)} />}
    </div>
  );
}

function Conversation({ id, onEdit }: { id: number; onEdit: () => void }) {
  const { t } = useTranslation();
  const thread = useThread(id);
  const labels = useAnnotations(id, 'labels');
  const me = useMe().data;
  const active = labels.data ?? [];
  const mine = active.find((row) => row.created_by_id === me?.id);
  const status = active[0]?.review_status ?? 'unlabeled';
  if (thread.error) return <Retry error={thread.error} retry={() => void thread.refetch()} />;
  if (!thread.data) return <Spin />;
  return (
    <div className={styles.content}>
      <Panel index={1} aria-labelledby="mail-subject">
        <PanelHeader
          id="mail-subject"
          title={thread.data.subject || t('threads.noSubject')}
          extra={
            <div className={styles.flag}>
              {labels.data && <Status status={status} />}
              <Link to={`/threads/${id}`} target="_blank" rel="noopener noreferrer">
                {t('labeling.viewThread')}
              </Link>
            </div>
          }
        />
        <div className={styles.mail}>
          {thread.data.messages.map((mail) => (
            <article key={mail.id}>
              <div className={styles.meta}>
                <strong>
                  {mail.from_name || mail.from_address || t('threadDetail.unknownSender')}
                </strong>
                <time>{dayjs(mail.internal_date).format(t('threads.formats.dateTime'))}</time>
              </div>
              <p>{mail.cleaned_body || mail.body_text || t('labeling.noBody')}</p>
            </article>
          ))}
        </div>
      </Panel>
      {labels.error ? (
        <Retry error={labels.error} retry={() => void labels.refetch()} />
      ) : labels.isPending ? (
        <Spin />
      ) : (
        <>
          <Sheet key={mine?.id ?? 'new'} id={id} mine={mine} onEdit={onEdit} />
          {active.length > 0 && (
            <Panel index={3} aria-labelledby="choices">
              <PanelHeader id="choices" title={t('labeling.others')} />
              {status === 'disputed' && (
                <Alert type="warning" showIcon title={t('labeling.dispute')} />
              )}
              {active.map((row) => (
                <Choice key={row.id} row={row} own={me?.id === row.created_by_id} onEdit={onEdit} />
              ))}
            </Panel>
          )}
        </>
      )}
    </div>
  );
}

function Sheet({ id, mine, onEdit }: { id: number; mine?: AnnotationItem; onEdit: () => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const category = useCategoryName();
  const report = useReportError();
  const submit = useAnnotate(id);
  return (
    <LabelForm
      mine={
        mine
          ? { is_license: !!mine.is_license, value: String(mine.new_value), reason: mine.reason }
          : null
      }
      category={category}
      completed={!!mine}
      pending={submit.isPending}
      onEdit={onEdit}
      onSave={({ is_license, value, reason }) => {
        onEdit();
        void submit
          .mutateAsync({ field: 'business_label', isLicense: is_license, value, reason })
          .then((result) => {
            if (result.review_status === 'disputed') void message.warning(t('labeling.dispute'));
            else void message.success(t('labeling.saved'));
          }, report);
      }}
    />
  );
}

function Choice({ row, own, onEdit }: { row: AnnotationItem; own: boolean; onEdit: () => void }) {
  const { t } = useTranslation();
  const category = useCategoryName();
  const revoke = useRevokeAnnotation(row.thread_id);
  const decide = useAdjudicateAnnotation(row.thread_id);
  const author = own
    ? t('annotations.by.you')
    : row.created_by_name || t('annotations.by.admin', { id: row.created_by_id });
  return (
    <article className={styles.choice}>
      <div>
        <div className={styles.meta}>
          {author} · {dayjs(row.created_at).format(t('threads.formats.dateTime'))}
        </div>
        <strong>
          {row.is_license ? t('labeling.license') : t('labeling.platform')} ·{' '}
          {row.is_license
            ? t(`routing.intent.${row.license_label as LicenseIntent}`)
            : category(String(row.platform_label))}
        </strong>
      </div>
      {row.is_final && <Tag color="green">{t('labeling.final')}</Tag>}
      {row.review_status === 'disputed' && (
        <Popconfirm
          title={t('labeling.confirm')}
          okText={t('labeling.choose')}
          onConfirm={() => {
            onEdit();
            decide.mutate(row.id);
          }}
        >
          <Button size="small" loading={decide.isPending}>
            {t('labeling.choose')}
          </Button>
        </Popconfirm>
      )}
      {own && (
        <Popconfirm
          title={t('annotations.revoke.title')}
          description={t('labeling.remove')}
          okText={t('annotations.revoke.ok')}
          onConfirm={() => {
            onEdit();
            revoke.mutate(row.id);
          }}
        >
          <Button size="small" type="text" danger loading={revoke.isPending}>
            {t('annotations.revoke.action')}
          </Button>
        </Popconfirm>
      )}
    </article>
  );
}
