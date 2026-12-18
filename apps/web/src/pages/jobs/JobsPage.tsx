import { Button, Select, Table, Tooltip } from 'antd';
import type { TableColumnsType } from 'antd';
import dayjs from 'dayjs';
import type { LucideIcon } from 'lucide-react';
import {
  CalendarDays,
  CalendarRange,
  CloudOff,
  Cog,
  History,
  Lightbulb,
  RefreshCw,
  SearchX,
  Send,
  Sparkles,
} from 'lucide-react';
import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import type { JobName, JobRun, JobStatus } from '@/api/jobs';
import { JOB_NAMES, JOB_STATUSES, useJobs } from '@/api/jobs';
import { describeError } from '@/app/errorMessage';
import { ListEmpty, ListFilters, ListHead, ListPanel } from '@/components/ListPanel';
import listStyles from '@/components/ListPanel.module.css';
import { PageHeader } from '@/components/PageHeader';
import { paginationOf } from '@/components/pagination';
import { StatusScreen } from '@/components/StatusScreen';
import type { StatusTone } from '@/components/StatusTag';
import { StatusTag } from '@/components/StatusTag';
import { useFormat } from '@/i18n/format';

import styles from './JobsPage.module.css';
import type { JobListState } from './jobsState';
import {
  activeJobFilters,
  durationOf,
  formatDuration,
  readJobState,
  splitDetails,
  writeJobState,
} from './jobsState';

const JOB_ICONS: Record<JobName, LucideIcon> = {
  sync: RefreshCw,
  classify: Sparkles,
  license_dispatch: Send,
  send: Send,
  daily_digest: CalendarDays,
  weekly_digest: CalendarRange,
  mine_suggestions: Lightbulb,
};

const STATUS_TONES: Record<JobStatus, StatusTone> = {
  running: 'info',
  succeeded: 'success',
  failed: 'danger',
};

const isKnownJob = (name: string): name is JobName => JOB_NAMES.includes(name as JobName);

const jobLabel = (name: string, t: TFunction) => (isKnownJob(name) ? t(`jobNames.${name}`) : name);

/** Runs of the worker's jobs, newest first; refreshes itself while a run is going. */
export function JobsPage() {
  const { t } = useTranslation();
  const [search, setSearch] = useSearchParams();
  const state = readJobState(search);
  const jobs = useJobs(state);
  const filtered = activeJobFilters(state) > 0;
  const running = jobs.data?.items.some((run) => run.status === 'running') ?? false;

  const update = (changes: Partial<JobListState>) => {
    const page = 'page' in changes ? (changes.page ?? 1) : 1;
    setSearch(writeJobState({ ...state, ...changes, page }), { replace: true });
  };
  const clear = () => update({ jobNames: [], statuses: [] });

  return (
    <>
      <PageHeader title={t('pages.jobs.title')} description={t('pages.jobs.description')} />
      <ListPanel id="jobs-heading">
        <ListHead
          id="jobs-heading"
          total={jobs.data?.total}
          unit={t('jobs.total', { count: jobs.data?.total ?? 0 })}
          title={t('pages.jobs.title')}
          hint={t('jobs.hint')}
          fetching={jobs.isFetching}
          onRefresh={() => void jobs.refetch()}
          extra={
            running && (
              <span className={styles.live}>
                <StatusTag tone="info" live>
                  {t('jobs.autoRefresh')}
                </StatusTag>
              </span>
            )
          }
        />
        <ListFilters
          label={t('jobs.filters.label')}
          active={activeJobFilters(state)}
          onClear={clear}
        >
          <Select<JobName[]>
            mode="multiple"
            className={styles.jobSelect}
            value={state.jobNames}
            options={JOB_NAMES.map((name) => ({ value: name, label: t(`jobNames.${name}`) }))}
            onChange={(jobNames) => update({ jobNames })}
            placeholder={t('jobs.filters.job')}
            aria-label={t('jobs.filters.job')}
            maxTagCount="responsive"
            allowClear
            showSearch={{ optionFilterProp: 'label' }}
            popupMatchSelectWidth={false}
          />
          <Select<JobStatus[]>
            mode="multiple"
            className={styles.statusSelect}
            value={state.statuses}
            options={JOB_STATUSES.map((s) => ({ value: s, label: t(`jobStatuses.${s}`) }))}
            optionRender={(option) => (
              <StatusTag tone={STATUS_TONES[option.value as JobStatus]}>{option.label}</StatusTag>
            )}
            onChange={(statuses) => update({ statuses })}
            placeholder={t('jobs.filters.status')}
            aria-label={t('jobs.filters.status')}
            maxTagCount="responsive"
            allowClear
            showSearch={false}
            popupMatchSelectWidth={false}
          />
        </ListFilters>

        {jobs.error && !jobs.data ? (
          <StatusScreen
            icon={CloudOff}
            tone="danger"
            title={t('jobs.error')}
            description={describeError(jobs.error, t)}
            actions={
              <Button type="primary" loading={jobs.isFetching} onClick={() => void jobs.refetch()}>
                {t('list.retry')}
              </Button>
            }
          />
        ) : (
          <div
            className={listStyles.tableWrap}
            data-refreshing={jobs.isPlaceholderData || undefined}
          >
            <JobTable
              state={state}
              items={jobs.data?.items}
              total={jobs.data?.total ?? 0}
              loading={jobs.isPending}
              filtered={filtered}
              onChange={update}
              onClear={clear}
            />
          </div>
        )}
      </ListPanel>
    </>
  );
}

interface JobTableProps {
  state: JobListState;
  items: JobRun[] | undefined;
  total: number;
  loading: boolean;
  filtered: boolean;
  onChange: (changes: Partial<JobListState>) => void;
  onClear: () => void;
}

function JobTable({ state, items, total, loading, filtered, onChange, onClear }: JobTableProps) {
  const { t } = useTranslation();
  const format = useFormat();

  const columns: TableColumnsType<JobRun> = [
    {
      key: 'job',
      title: t('jobs.columns.job'),
      render: (_, run) => {
        const Icon = isKnownJob(run.job_name) ? JOB_ICONS[run.job_name] : Cog;
        return (
          <div className={styles.jobCell}>
            <span className={styles.jobIcon} data-job={run.job_name} aria-hidden="true">
              <Icon size={15} />
            </span>
            <span className={styles.stack}>
              <strong>{jobLabel(run.job_name, t)}</strong>
              <span className={styles.muted}>{t('jobs.runId', { id: run.id })}</span>
            </span>
          </div>
        );
      },
    },
    {
      key: 'status',
      title: t('jobs.columns.status'),
      width: 140,
      render: (_, run) => (
        <StatusTag tone={STATUS_TONES[run.status]} live={run.status === 'running'}>
          {t(`jobStatuses.${run.status}`)}
        </StatusTag>
      ),
    },
    {
      key: 'started',
      title: t('jobs.columns.started'),
      width: 160,
      render: (_, run) => {
        const at = dayjs(run.started_at);
        return (
          <Tooltip title={at.format(t('threads.formats.full'))}>
            <span className={styles.stack}>
              <span className={styles.when}>{at.format('HH:mm:ss')}</span>
              <span className={styles.muted}>{at.format(t('threads.formats.day'))}</span>
            </span>
          </Tooltip>
        );
      },
    },
    {
      key: 'duration',
      title: t('jobs.columns.duration'),
      width: 130,
      render: (_, run) => {
        const ms = durationOf(run);
        if (run.status === 'running')
          return <span className={styles.muted}>{t('jobs.running')}</span>;
        return ms === undefined ? (
          <span className={styles.muted}>–</span>
        ) : (
          <span className="tabular">{formatDuration(ms)}</span>
        );
      },
    },
    {
      key: 'processed',
      title: t('jobs.columns.processed'),
      width: 120,
      align: 'end',
      render: (_, run) => (
        <span className={styles.number}>{format.number(run.processed_count)}</span>
      ),
    },
    {
      key: 'attempt',
      title: t('jobs.columns.attempt'),
      width: 110,
      render: (_, run) =>
        run.attempt > 1 ? (
          <span className={styles.retry}>{t('jobs.retry', { attempt: run.attempt })}</span>
        ) : (
          <span className={styles.muted}>{t('jobs.firstTry')}</span>
        ),
    },
    {
      key: 'error',
      title: t('jobs.columns.error'),
      render: (_, run) => {
        if (!run.error_code) return <span className={styles.muted}>–</span>;
        return (
          <span className={styles.error}>
            <code>{run.error_code}</code>
            {run.details.retryable === false && (
              <span className={styles.final}>{t('jobs.notRetried')}</span>
            )}
            {run.error_detail && (
              <Tooltip title={run.error_detail}>
                <span className={styles.errorDetail}>{run.error_detail}</span>
              </Tooltip>
            )}
          </span>
        );
      },
    },
  ];

  return (
    <Table<JobRun>
      className={listStyles.table}
      rowKey="id"
      columns={columns}
      dataSource={items}
      loading={loading}
      scroll={{ x: 980 }}
      rowClassName={(run) => (run.status === 'failed' ? (styles.failedRow ?? '') : '')}
      expandable={{
        expandedRowRender: (run) => <RunDetails run={run} />,
        rowExpandable: (run) => {
          const { facts, steps } = splitDetails(run.details);
          return facts.length + steps.length > 0 || !!run.error_detail;
        },
      }}
      onChange={(pagination) => {
        const pageSize = pagination.pageSize ?? state.pageSize;
        onChange({ pageSize, page: pageSize !== state.pageSize ? 1 : (pagination.current ?? 1) });
      }}
      pagination={paginationOf({
        page: state.page,
        pageSize: state.pageSize,
        total,
        t,
        number: format.number,
      })}
      locale={{
        emptyText: loading ? (
          <span className={listStyles.loadingRows} />
        ) : filtered ? (
          <ListEmpty
            icon={SearchX}
            title={t('jobs.empty.filtered')}
            hint={t('jobs.empty.filteredHint')}
            action={<Button onClick={onClear}>{t('list.clearFilters')}</Button>}
          />
        ) : (
          <ListEmpty icon={History} title={t('jobs.empty.title')} hint={t('jobs.empty.hint')} />
        ),
      }}
    />
  );
}

/** Whole-run counts, then each pipeline step with its own. */
function RunDetails({ run }: { run: JobRun }) {
  const { t } = useTranslation();
  const format = useFormat();
  const { facts, steps } = splitDetails(run.details);
  const show = (key: string, value: string | number | boolean | null) => {
    if (typeof value === 'number') {
      return key.endsWith('_ms') ? formatDuration(value) : format.number(value);
    }
    if (typeof value === 'boolean') return t(value ? 'jobs.details.yes' : 'jobs.details.no');
    return value ?? '–';
  };

  return (
    <div className={styles.details}>
      {run.error_detail && (
        <div className={styles.detailError}>
          <strong>{t('jobs.details.error')}</strong>
          <p>{run.error_detail}</p>
        </div>
      )}
      {facts.length > 0 && (
        <dl className={styles.facts}>
          {facts.map(([key, value]) => (
            <div key={key}>
              <dt>{key}</dt>
              <dd>{show(key, value)}</dd>
            </div>
          ))}
        </dl>
      )}
      {steps.length > 0 && (
        <ol className={styles.steps} aria-label={t('jobs.details.steps')}>
          {steps.map((step, i) => (
            <li key={step.name} className={styles.step}>
              <span className={styles.stepIndex} aria-hidden="true">
                {i + 1}
              </span>
              <div className={styles.stepBody}>
                <strong>{step.name}</strong>
                <dl>
                  {step.values.map(([key, value]) => (
                    <div key={key}>
                      <dt>{key}</dt>
                      <dd>{show(key, value)}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
