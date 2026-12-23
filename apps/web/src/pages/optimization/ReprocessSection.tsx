import { App, Button, DatePicker, Segmented, Table, Tooltip } from 'antd';
import type { TableColumnsType } from 'antd';
import dayjs from 'dayjs';
import { ArrowRight, Check, ListChecks, Lock, Play, SearchX, X } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { BatchJob } from '@/api/batchJobs';
import { useBatchJobs } from '@/api/batchJobs';
import type { DateRange, FieldChange, Proposal, ProposalStatus } from '@/api/reprocess';
import {
  useDecideProposal,
  useProposals,
  useReprocessEstimate,
  useStartReprocess,
} from '@/api/reprocess';
import { useIsAdmin } from '@/api/session';
import { describeError } from '@/app/errorMessage';
import { DEFAULT_PAGE_SIZE } from '@/app/urlParams';
import { AdminButton } from '@/components/AdminButton';
import { ListEmpty } from '@/components/ListPanel';
import listStyles from '@/components/ListPanel.module.css';
import { paginationOf } from '@/components/pagination';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';
import settingsStyles from '@/pages/settings/SettingsPage.module.css';
import { SectionError, SectionHead, SectionLoading } from '@/pages/settings/SettingsParts';
import { useValueLabel } from '@/pages/threads/useValueLabel';

import { BatchJobList } from './BatchJobList';
import { isProposalField, lastWeek } from './improvementState';
import styles from './OptimizationPage.module.css';
import { valueText } from './optimizationState';

const DAY = 'YYYY-MM-DD';
const STATUSES: readonly ProposalStatus[] = ['pending', 'applied', 'discarded'];

/** Forced reprocessing with the active configuration and the change list it produces. */
export function ReprocessSection() {
  return (
    <>
      <StartPanel />
      <ProposalsPanel />
    </>
  );
}

function StartPanel() {
  const { t } = useTranslation();
  const { modal, message } = App.useApp();
  const format = useFormat();
  const [range, setRange] = useState<DateRange>(() => lastWeek());
  const estimate = useReprocessEstimate(range);
  const jobs = useBatchJobs('reprocess');
  const start = useStartReprocess();
  const plan = estimate.data;

  const describe = (job: BatchJob) => {
    const { start: from, end: to } = job.params as { start?: string; end?: string };
    if (!from || !to) return t('optimization.reprocess.title');
    return t('optimization.reprocess.range', {
      from: dayjs(from).format(t('threads.formats.day')),
      to: dayjs(to).subtract(1, 'day').format(t('threads.formats.day')),
    });
  };

  const startNow = () =>
    modal.confirm({
      title: t('optimization.reprocess.confirm.title'),
      content: t('optimization.reprocess.confirm.content', { count: plan?.conversations ?? 0 }),
      okText: t('optimization.reprocess.start'),
      cancelText: t('list.cancel'),
      onOk: () =>
        start.mutateAsync(range).then(
          () => void message.success(t('optimization.reprocess.started')),
          () => undefined,
        ),
    });

  return (
    <Panel index={0} className={settingsStyles.card} aria-labelledby="optimization-reprocess">
      <SectionHead
        id="optimization-reprocess"
        title={t('optimization.reprocess.title')}
        hint={t('optimization.reprocess.hint')}
      />
      <div className={styles.reprocessForm}>
        <DatePicker.RangePicker
          value={[dayjs(range.date_from), dayjs(range.date_to)]}
          allowClear={false}
          disabledDate={(day) => day.isAfter(dayjs(), 'day')}
          onChange={(value) => {
            const [from, to] = value ?? [];
            if (from && to) setRange({ date_from: from.format(DAY), date_to: to.format(DAY) });
          }}
          aria-label={t('optimization.reprocess.dates')}
        />
        <span className={styles.quiet} role="status">
          {!plan
            ? t('optimization.loading')
            : plan.conversations === 0
              ? t('optimization.reprocess.nothing')
              : !plan.allowed
                ? t(
                    `optimization.jobs.refused.${plan.reason === 'budget' ? 'budget' : 'batch_size'}`,
                    {
                      count: plan.conversations,
                      tokens: format.number(plan.tokens),
                    },
                  )
                : !plan.uses_token_budget
                  ? t('optimization.reprocess.simulated', { count: plan.conversations })
                  : t('optimization.reprocess.estimate', {
                      count: plan.conversations,
                      tokens: format.number(plan.tokens),
                    })}
        </span>
        <AdminButton
          type="primary"
          icon={<Play size={14} />}
          disabled={!plan || !plan.allowed || plan.conversations === 0}
          loading={start.isPending}
          onClick={startNow}
        >
          {t('optimization.reprocess.start')}
        </AdminButton>
      </div>
      <h3 className={styles.areaTitle}>{t('optimization.jobs.title')}</h3>
      <BatchJobList kind="reprocess" items={jobs.data?.items} describe={describe} />
    </Panel>
  );
}

function ProposalsPanel() {
  const { t } = useTranslation();
  const { message, notification } = App.useApp();
  const admin = useIsAdmin();
  const [status, setStatus] = useState<ProposalStatus>('pending');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const [selected, setSelected] = useState<number[]>([]);
  const [running, setRunning] = useState<'apply' | 'discard' | null>(null);
  const list = useProposals(status, page, pageSize);
  const decide = useDecideProposal();

  if (!list.data) {
    return list.error ? (
      <SectionError
        error={list.error}
        onRetry={() => void list.refetch()}
        retrying={list.isFetching}
      />
    ) : (
      <SectionLoading cards={1} />
    );
  }

  const shown = selected.filter((id) => list.data.items.some((item) => item.id === id));
  const decideMany = async (ids: number[], action: 'apply' | 'discard') => {
    setRunning(action);
    const results = await Promise.allSettled(ids.map((id) => decide.mutateAsync({ id, action })));
    setRunning(null);
    setSelected([]);
    const done = results.filter((result) => result.status === 'fulfilled').length;
    const errors = results.flatMap((result) =>
      result.status === 'rejected' ? [result.reason as unknown] : [],
    );
    if (done > 0) {
      void message.success(t(`optimization.reprocess.done.${action}`, { count: done }));
    }
    if (errors.length > 0) {
      notification.warning({
        key: 'decide-proposals',
        title: t('optimization.reprocess.failed', { count: errors.length }),
        description: describeError(errors[0], t),
        placement: 'bottomRight',
      });
    }
  };

  const selectable = admin && status === 'pending';
  return (
    <Panel index={1} className={settingsStyles.tableCard} aria-labelledby="optimization-proposals">
      <SectionHead
        id="optimization-proposals"
        title={t('optimization.reprocess.proposals', { count: list.data.total })}
        hint={t('optimization.reprocess.proposalsHint')}
        mode="now"
      />
      <div className={styles.toolbar}>
        <Segmented<ProposalStatus>
          size="small"
          value={status}
          onChange={(value) => {
            setStatus(value);
            setPage(1);
            setSelected([]);
          }}
          aria-label={t('optimization.reprocess.status')}
          options={STATUSES.map((value) => ({
            value,
            label: t(`optimization.reprocess.statuses.${value}`),
          }))}
        />
        {selectable && (
          <div className={styles.batch}>
            <Button
              icon={<X size={14} />}
              disabled={shown.length === 0 || running === 'apply'}
              loading={running === 'discard'}
              onClick={() => void decideMany(shown, 'discard')}
            >
              {t('optimization.reprocess.discardSelected', { count: shown.length })}
            </Button>
            <Button
              type="primary"
              icon={<Check size={14} />}
              disabled={shown.length === 0 || running === 'discard'}
              loading={running === 'apply'}
              onClick={() => void decideMany(shown, 'apply')}
            >
              {t('optimization.reprocess.applySelected', { count: shown.length })}
            </Button>
          </div>
        )}
      </div>
      {list.data.total === 0 ? (
        status === 'pending' ? (
          <ListEmpty
            icon={ListChecks}
            title={t('optimization.reprocess.empty')}
            hint={t('optimization.reprocess.emptyHint')}
          />
        ) : (
          <ListEmpty
            icon={SearchX}
            title={t('optimization.reprocess.emptyFiltered')}
            hint={t('optimization.reprocess.emptyFilteredHint')}
          />
        )
      ) : (
        <div className={listStyles.tableWrap} data-refreshing={list.isPlaceholderData || undefined}>
          <ProposalTable
            items={list.data.items}
            total={list.data.total}
            page={page}
            pageSize={pageSize}
            selected={selectable ? shown : null}
            busy={running !== null}
            onSelect={setSelected}
            onDecide={(id, action) => void decideMany([id], action)}
            onPage={(next, size) => {
              setPage(size !== pageSize ? 1 : next);
              setPageSize(size);
            }}
          />
        </div>
      )}
    </Panel>
  );
}

interface ProposalTableProps {
  items: Proposal[];
  total: number;
  page: number;
  pageSize: number;
  /** Null when rows cannot be selected. */
  selected: number[] | null;
  busy: boolean;
  onSelect: (ids: number[]) => void;
  onDecide: (id: number, action: 'apply' | 'discard') => void;
  onPage: (page: number, pageSize: number) => void;
}

function ProposalTable({
  items,
  total,
  page,
  pageSize,
  selected,
  busy,
  onSelect,
  onDecide,
  onPage,
}: ProposalTableProps) {
  const { t } = useTranslation();
  const format = useFormat();

  const columns: TableColumnsType<Proposal> = [
    {
      key: 'thread',
      title: t('optimization.reprocess.columns.thread'),
      width: 220,
      render: (_, item) => (
        <span className={settingsStyles.stack}>
          <Link to={`/threads/${item.thread_id}`}>
            {item.thread_subject || t('threads.noSubject')}
          </Link>
          <span className={settingsStyles.muted}>
            {dayjs(item.created_at).format(t('threads.formats.dateTime'))}
          </span>
        </span>
      ),
    },
    {
      key: 'changes',
      title: t('optimization.reprocess.columns.changes'),
      render: (_, item) =>
        item.diff.length === 0 ? (
          <span className={settingsStyles.muted}>{t('optimization.reprocess.noChanges')}</span>
        ) : (
          <ul className={styles.fieldChanges}>
            {item.diff.map((change) => (
              <li key={change.field}>
                <FieldChangeRow change={change} />
              </li>
            ))}
          </ul>
        ),
    },
  ];
  if (selected) {
    columns.push({
      key: 'actions',
      title: t('settings.columns.actions'),
      width: 170,
      align: 'end',
      render: (_, item) => (
        <span className={settingsStyles.actions}>
          <Button size="small" disabled={busy} onClick={() => onDecide(item.id, 'discard')}>
            {t('optimization.reprocess.discard')}
          </Button>
          <Button
            size="small"
            type="primary"
            ghost
            disabled={busy}
            onClick={() => onDecide(item.id, 'apply')}
          >
            {t('optimization.reprocess.apply')}
          </Button>
        </span>
      ),
    });
  }

  return (
    <Table<Proposal>
      className={listStyles.table}
      rowKey="id"
      columns={columns}
      dataSource={items}
      scroll={{ x: 860 }}
      rowSelection={
        selected
          ? {
              selectedRowKeys: selected,
              onChange: (keys) => onSelect(keys.map(Number)),
            }
          : undefined
      }
      onChange={(pagination) => onPage(pagination.current ?? 1, pagination.pageSize ?? pageSize)}
      pagination={paginationOf({ page, pageSize, total, t, number: format.number })}
    />
  );
}

function FieldChangeRow({ change }: { change: FieldChange }) {
  const { t } = useTranslation();
  const label = useValueLabel();
  const show = (value: unknown) => {
    if (value === null || value === undefined || value === '')
      return t('optimization.changes.noValue');
    if (change.field === 'category' && typeof value === 'string') return label('category', value);
    return valueText(value);
  };
  return (
    <div className={styles.fieldChange} data-locked={change.locked || undefined}>
      <span className={styles.fieldName}>
        {isProposalField(change.field)
          ? t(`optimization.reprocess.fields.${change.field}`)
          : change.field}
        {change.locked && (
          <Tooltip title={t('optimization.reprocess.locked')}>
            <Lock size={12} aria-label={t('optimization.reprocess.locked')} />
          </Tooltip>
        )}
      </span>
      <span className={styles.change}>
        <span className={styles.before}>{show(change.before)}</span>
        <ArrowRight size={13} aria-hidden="true" className={styles.arrow} />
        <span className={styles.after}>{show(change.after)}</span>
      </span>
    </div>
  );
}
