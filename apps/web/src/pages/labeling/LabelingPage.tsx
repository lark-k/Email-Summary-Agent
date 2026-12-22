import {
  Alert,
  App,
  Button,
  Empty,
  Input,
  Pagination,
  Popconfirm,
  Radio,
  Select,
  Spin,
  Tag,
} from 'antd';
import dayjs from 'dayjs';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { AnnotationItem, ReviewStatus } from '@/api/annotations';
import {
  LABEL_PAGE_SIZE,
  REVIEW_STATUSES,
  useAdjudicateAnnotation,
  useAnnotate,
  useAnnotations,
  useLabelThreads,
  useRevokeAnnotation,
} from '@/api/annotations';
import { useMe } from '@/api/session';
import type { LicenseIntent } from '@/api/threads';
import { LICENSE_INTENTS, useThread } from '@/api/threads';
import { describeError } from '@/app/errorMessage';
import { useReportError } from '@/app/useReportError';
import { PageHeader } from '@/components/PageHeader';
import { Panel, PanelHeader } from '@/components/Panel';
import { useCategoryName } from '@/i18n/useCategoryName';

import styles from './LabelingPage.module.css';

// The sheet includes the seeded categories only, even when the live catalog changes.
const PLATFORM = [
  'tech_support_others_desktop',
  'tech_support_others_enterprise',
  'tech_support_reset',
  'tech_support_activation',
  'tech_support_others_app',
  'invoice_extend',
  'invoice_new',
  'inquiry',
  'free_trial_new',
  'quote_extend',
  'quote_new',
  'demo',
  'unclassified',
] as const;

function Status({ status }: { status: ReviewStatus }) {
  const { t } = useTranslation();
  const colors = { unlabeled: 'default', labeled: 'blue', disputed: 'orange', reviewed: 'green' };
  return <Tag color={colors[status]}>{t(`labeling.status.${status}`)}</Tag>;
}

function Retry({ error, retry }: { error: unknown; retry: () => void }) {
  const { t } = useTranslation();
  return (
    <Alert
      type="error"
      title={describeError(error, t)}
      action={<Button onClick={retry}>{t('labeling.retry')}</Button>}
    />
  );
}

export function LabelingPage() {
  const { t } = useTranslation();
  const [q, setQuery] = useState('');
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState<ReviewStatus>();
  const [chosen, choose] = useState<number>();
  const threads = useLabelThreads(q, status, page);
  const current = chosen ?? threads.data?.items[0]?.id;
  const go = (next: number) => {
    choose(undefined);
    setPage(next);
  };
  return (
    <>
      <PageHeader title={t('labeling.title')} description={t('labeling.description')} />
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
          <Select
            allowClear
            aria-label={t('labeling.all')}
            placeholder={t('labeling.all')}
            value={status}
            onChange={(value: ReviewStatus | undefined) => {
              setStatus(value);
              go(1);
            }}
            options={REVIEW_STATUSES.map((value) => ({
              value,
              label: t(`labeling.status.${value}`),
            }))}
          />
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
    </>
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
  const [flag, setFlag] = useState(mine?.is_license ?? undefined);
  const [value, setValue] = useState(String(mine?.new_value ?? ''));
  const unchanged = flag === mine?.is_license && value === mine?.new_value;
  const save = () => {
    onEdit();
    void submit
      .mutateAsync({ field: 'business_label', isLicense: flag, value, reason: '' })
      .then((result) => {
        if (result.review_status === 'disputed') void message.warning(t('labeling.dispute'));
        else void message.success(t('labeling.saved'));
      }, report);
  };
  return (
    <Panel index={2} aria-labelledby="mine">
      <PanelHeader id="mine" title={t('labeling.mine')} />
      <div className={styles.form}>
        <div className={styles.flag}>
          <strong>{t('labeling.flag')}</strong>
          <Radio.Group
            name="is-license"
            aria-label={t('labeling.flag')}
            disabled={submit.isPending}
            value={flag}
            onChange={(e) => {
              onEdit();
              setFlag(e.target.value as boolean);
              setValue('');
            }}
          >
            <Radio value={true}>{t('labeling.yes')}</Radio>
            <Radio value={false}>{t('labeling.no')}</Radio>
          </Radio.Group>
        </div>
        {flag !== undefined && (
          <Radio.Group
            name="subtype"
            key={String(flag)}
            className={styles.options}
            aria-label={t('labeling.group')}
            disabled={submit.isPending}
            value={value}
            onChange={(e) => {
              onEdit();
              setValue(e.target.value as string);
            }}
          >
            {flag
              ? LICENSE_INTENTS.map((code) => (
                  <Radio key={code} value={code}>
                    {t(`routing.intent.${code}`)}
                  </Radio>
                ))
              : PLATFORM.map((code) => (
                  <Radio key={code} value={code}>
                    {category(code)}
                  </Radio>
                ))}
          </Radio.Group>
        )}
        <Button
          type="primary"
          disabled={!value || unchanged}
          loading={submit.isPending}
          onClick={save}
        >
          {t(mine ? 'labeling.update' : 'labeling.save')}
        </Button>
      </div>
    </Panel>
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
