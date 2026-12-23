import { useQueryClient } from '@tanstack/react-query';
import { Progress } from 'antd';
import dayjs from 'dayjs';
import { CircleStop } from 'lucide-react';
import type { ReactNode } from 'react';
import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import type { BatchJob, BatchKind } from '@/api/batchJobs';
import { useCancelBatchJob } from '@/api/batchJobs';
import { AdminButton } from '@/components/AdminButton';
import { useFormat } from '@/i18n/format';
import settingsStyles from '@/pages/settings/SettingsPage.module.css';

import { progressOf } from './improvementState';
import styles from './OptimizationPage.module.css';

const REFRESH_ON_FINISH: Record<BatchKind, string[][]> = {
  eval: [['evaluations'], ['metrics']],
  reprocess: [['reprocess']],
};

interface BatchJobListProps {
  kind: BatchKind;
  items: BatchJob[] | undefined;
  /** What the run worked on, such as the configuration or the date range. */
  describe: (job: BatchJob) => ReactNode;
}

/** The latest runs of a kind; when one finishes, what it produced is loaded again. */
export function BatchJobList({ kind, items, describe }: BatchJobListProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const client = useQueryClient();
  const cancel = useCancelBatchJob();
  const running = useRef<Set<number> | null>(null);

  useEffect(() => {
    if (!items) return;
    const now = new Set(items.filter((job) => job.status === 'running').map((job) => job.id));
    const finished = [...(running.current ?? [])].some((id) => !now.has(id));
    running.current = now;
    if (finished) {
      for (const queryKey of REFRESH_ON_FINISH[kind]) void client.invalidateQueries({ queryKey });
    }
  }, [items, kind, client]);

  if (!items || items.length === 0) {
    return <p className={styles.quiet}>{t(`optimization.jobs.empty.${kind}`)}</p>;
  }

  return (
    <ul className={styles.jobs} aria-label={t('optimization.jobs.title')}>
      {items.map((job) => {
        const share = progressOf(job);
        const size = job.params.batch_size;
        const showBatch =
          kind === 'eval' &&
          job.status === 'running' &&
          typeof size === 'number' &&
          size > 0 &&
          job.estimated_count > size;
        return (
          <li key={job.id} className={styles.job} data-status={job.status}>
            <div className={styles.jobHead}>
              <span className={styles.jobStatus} data-status={job.status}>
                {t(`optimization.jobs.statuses.${job.status}`)}
              </span>
              <span className={styles.jobTarget}>{describe(job)}</span>
              {showBatch && (
                <span className={styles.batchPlan}>
                  {t('modelEval.progress', {
                    current: Math.ceil(
                      Math.min(job.processed_count + 1, job.estimated_count) / size,
                    ),
                    total: Math.ceil(job.estimated_count / size),
                  })}{' '}
                  · {format.ratio(share)}
                </span>
              )}
              <span className={settingsStyles.muted}>
                {dayjs(job.started_at).format(t('threads.formats.dateTime'))}
              </span>
            </div>
            {job.status === 'rejected' ? (
              <p className={styles.jobReason}>
                {t(
                  `optimization.jobs.refused.${job.reason === 'budget' ? 'budget' : 'batch_size'}`,
                  {
                    count: job.estimated_count,
                    tokens: format.number(job.estimated_tokens),
                  },
                )}
              </p>
            ) : (
              <div className={styles.jobProgress}>
                <Progress
                  percent={Math.round(share * 100)}
                  size="small"
                  status={
                    job.status === 'running'
                      ? 'active'
                      : job.status === 'succeeded'
                        ? 'success'
                        : 'exception'
                  }
                  showInfo={false}
                  aria-label={t('optimization.jobs.progress')}
                />
                <span className={settingsStyles.muted}>
                  {t('optimization.jobs.processed', {
                    done: format.number(job.processed_count),
                    total: format.number(job.estimated_count),
                  })}
                </span>
                {job.status === 'running' && (
                  <AdminButton
                    size="small"
                    icon={<CircleStop size={13} />}
                    disabled={job.cancel_requested}
                    loading={cancel.isPending && cancel.variables === job.id}
                    onClick={() => cancel.mutate(job.id)}
                  >
                    {t(
                      job.cancel_requested
                        ? 'optimization.jobs.stopping'
                        : 'optimization.jobs.cancel',
                    )}
                  </AdminButton>
                )}
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}
