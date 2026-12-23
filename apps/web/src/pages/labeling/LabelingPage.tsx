import { Alert, App, Button, Empty, Input, Popconfirm, Spin, Tag } from 'antd';
import dayjs from 'dayjs';
import { ArrowLeft, ListChecks, Scale } from 'lucide-react';
import { lazy, Suspense, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import {
  type AnnotationItem,
  useAdjudicateAnnotation,
  useAnnotate,
  useAnnotations,
  useLabelConversation,
  useLabelThreads,
  useRevokeAnnotation,
} from '@/api/annotations';
import { useMe } from '@/api/session';
import type { LicenseIntent } from '@/api/threads';
import { useReportError } from '@/app/useReportError';
import { PageHeader } from '@/components/PageHeader';
import { Panel } from '@/components/Panel';
import { useCategoryName } from '@/i18n/useCategoryName';
import { DatasetStatsButton } from '@/pages/datasets';

import { ConversationFilters, ResultSummary, type ThreadFilters } from './AssignmentFilters';
import { Conversation } from './Conversation';
import { currentId, type Cursor } from './cursor';
import { LabelForm, Retry } from './LabelForm';
import styles from './LabelingPage.module.css';
import { Queue, Steps } from './Queue';

const AssignedPage = lazy(() => import('./AssignedPage'));
const AssignmentManager = lazy(() => import('./AssignmentManager'));

export function LabelingPage() {
  const { t } = useTranslation();
  const me = useMe().data;
  const [params, setParams] = useSearchParams();
  if (me?.role === 'annotator')
    return (
      <Suspense fallback={<Spin />}>
        <AssignedPage key={me.id} userId={me.id} />
      </Suspense>
    );
  const managing = params.get('view') === 'assignments';
  const reviewing = params.get('view') === 'disputes';
  return (
    <>
      <PageHeader
        title={t(reviewing ? 'labeling.review' : 'labeling.title')}
        description={t(
          managing
            ? 'assignments.description'
            : reviewing
              ? 'labeling.reviewHint'
              : 'labeling.description',
        )}
        extra={
          managing || reviewing ? (
            <Button icon={<ArrowLeft size={16} />} onClick={() => setParams({})}>
              {t('assignments.back')}
            </Button>
          ) : (
            <>
              <DatasetStatsButton />
              <Button icon={<Scale size={16} />} onClick={() => setParams({ view: 'disputes' })}>
                {t('labeling.review')}
              </Button>
              <Button
                icon={<ListChecks size={16} />}
                onClick={() => setParams({ view: 'assignments' })}
              >
                {t('assignments.manage')}
              </Button>
            </>
          )
        }
      />
      {managing ? (
        <Suspense fallback={<Spin />}>
          <AssignmentManager />
        </Suspense>
      ) : (
        <AdminLabeling key={String(reviewing)} reviewing={reviewing} />
      )}
    </>
  );
}

function AdminLabeling({ reviewing }: { reviewing: boolean }) {
  const { t } = useTranslation();
  const [q, setQuery] = useState('');
  const [cursor, go] = useState<Cursor>({ page: 1 });
  const [filters, setFilters] = useState<ThreadFilters>(reviewing ? { status: 'disputed' } : {});
  const threads = useLabelThreads(q, filters.status, cursor.page, filters.business_line);
  const data = threads.data;
  const current = currentId(data, cursor, data?.items[0]?.id);
  return (
    <div className={styles.workspace} data-fill-viewport>
      <Queue
        title={t(reviewing ? 'labeling.disputedThreads' : 'labeling.threads')}
        data={data}
        go={go}
        current={current}
      >
        <Input.Search
          allowClear
          maxLength={200}
          aria-label={t('labeling.search')}
          placeholder={t('labeling.search')}
          onSearch={(text) => {
            setQuery(text.trim());
            go({ page: 1 });
          }}
        />
        {!reviewing && (
          <>
            <div className={styles.filters}>
              <ConversationFilters
                filters={filters}
                onChange={(next) => {
                  setFilters(next);
                  go({ page: 1 });
                }}
              />
            </div>
            {data && <ResultSummary counts={data.result_counts} />}
          </>
        )}
      </Queue>
      <Panel index={1} className={styles.detail}>
        {threads.error ? (
          <Retry error={threads.error} retry={() => void threads.refetch()} />
        ) : !data ? (
          <Spin />
        ) : current ? (
          <AdminConversation
            key={current}
            id={current}
            reviewing={reviewing}
            steps={<Steps data={data} go={go} current={current} />}
            onEdit={() => {
              if (cursor.pick !== current) go({ page: cursor.page, pick: current });
            }}
            onDecided={() => {
              if (filters.status === 'disputed' && cursor.page > 1 && data.items.length === 1)
                go((previous) =>
                  previous.pick === current ? { page: cursor.page - 1, pick: 'last' } : previous,
                );
            }}
          />
        ) : (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={t(
              reviewing && !q && cursor.page === 1 ? 'labeling.noDisputes' : 'labeling.empty',
            )}
          >
            {cursor.page > 1 && (
              <Button onClick={() => go({ page: 1 })}>{t('labeling.firstPage')}</Button>
            )}
          </Empty>
        )}
      </Panel>
    </div>
  );
}

interface AdminProps {
  id: number;
  steps: ReactNode;
  reviewing: boolean;
  onEdit: () => void;
  onDecided: () => void;
}

function AdminConversation({ id, reviewing, steps, onEdit, onDecided }: AdminProps) {
  const { t } = useTranslation();
  const thread = useLabelConversation(id);
  const labels = useAnnotations(id, 'labels');
  const me = useMe().data;
  const active = labels.data ?? [];
  const mine = active.find((row) => row.created_by_id === me?.id);
  const status = active[0]?.review_status ?? 'unlabeled';
  const category = useCategoryName();
  const { message } = App.useApp();
  const decide = useAdjudicateAnnotation(id, () => {
    void message.success(t('labeling.adopted'));
    onDecided();
  });
  const revoke = useRevokeAnnotation(id);
  if (thread.error) return <Retry error={thread.error} retry={() => void thread.refetch()} />;
  if (labels.error) return <Retry error={labels.error} retry={() => void labels.refetch()} />;
  if (!thread.data || !labels.data) return <Spin />;
  return (
    <Conversation
      conversation={thread.data}
      threadId={id}
      status={status}
      category={category}
      steps={steps}
    >
      {!reviewing && <Sheet key={mine?.id ?? 'new'} id={id} mine={mine} onEdit={onEdit} />}
      {active.length > 0 && (
        <section className={styles.review} aria-labelledby="choices">
          <h2 id="choices">{t('labeling.others')}</h2>
          {status === 'disputed' && <Alert type="warning" showIcon title={t('labeling.dispute')} />}
          <div className={styles.choices}>
            {active.map((row) => (
              <Choice
                key={row.id}
                row={row}
                own={me?.id === row.created_by_id}
                busy={revoke.isPending || decide.isPending}
                adopt={() => {
                  onEdit();
                  decide.mutate(row.id);
                }}
                remove={
                  !reviewing && me?.id === row.created_by_id
                    ? () => {
                        onEdit();
                        revoke.mutate(row.id);
                      }
                    : undefined
                }
              />
            ))}
          </div>
        </section>
      )}
    </Conversation>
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

interface ChoiceProps {
  row: AnnotationItem;
  own: boolean;
  busy: boolean;
  adopt: () => void;
  remove?: () => void;
}

function Choice({ row, own, busy, adopt, remove }: ChoiceProps) {
  const { t } = useTranslation();
  const category = useCategoryName();
  const author = own
    ? t('annotations.by.you')
    : row.created_by_name || t('annotations.by.admin', { id: row.created_by_id });
  return (
    <article className={styles.choice} data-final={row.is_final}>
      <div className={styles.meta}>
        <span>
          {author} · {dayjs(row.created_at).format(t('threads.formats.dateTime'))}
        </span>
        {row.is_final && <Tag color="green">{t('labeling.final')}</Tag>}
      </div>
      <strong>
        {row.is_license ? t('labeling.license') : t('labeling.platform')} ·{' '}
        {row.is_license
          ? t(`routing.intent.${row.license_label as LicenseIntent}`)
          : category(String(row.platform_label))}
      </strong>
      <p>{row.reason || t('labeling.noReason')}</p>
      {(row.review_status === 'disputed' || remove) && (
        <div className={styles.choiceActions}>
          {row.review_status === 'disputed' && (
            <Popconfirm
              title={t('labeling.confirm')}
              okText={t('labeling.choose')}
              onConfirm={adopt}
            >
              <Button size="small" disabled={busy}>
                {t('labeling.choose')}
              </Button>
            </Popconfirm>
          )}
          {remove && (
            <Popconfirm
              title={t('annotations.revoke.title')}
              description={t('labeling.remove')}
              okText={t('annotations.revoke.ok')}
              onConfirm={remove}
            >
              <Button size="small" type="text" danger disabled={busy}>
                {t('annotations.revoke.action')}
              </Button>
            </Popconfirm>
          )}
        </div>
      )}
    </article>
  );
}
