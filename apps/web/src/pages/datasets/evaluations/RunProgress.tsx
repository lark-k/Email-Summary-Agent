import { Alert, Button, Modal, Pagination, Popconfirm, Spin, Tag, Typography } from 'antd';
import dayjs from 'dayjs';
import { ChevronRight, Download, History, RotateCcw, Square } from 'lucide-react';
import { type CSSProperties, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { BusinessLine } from '@/api/annotations';
import {
  type Evaluation,
  type EvaluationDetail,
  useModelAction,
  useModelHistory,
} from '@/api/modelEvaluations';
import type { Exclusion } from '@/api/trainingExports';
import { describeDetailCode, describeError } from '@/app/errorMessage';
import { Panel } from '@/components/Panel';

import { LoadError } from '../shared';
import { shortVersion, trainingUrl } from '../trainingState';
import { Scores } from './Scores';
import { Propose } from './Release';
import training from '../Training.module.css';
import styles from './Evaluations.module.css';

const colors = {
  running: 'processing',
  completed: 'success',
  failed: 'error',
  interrupted: 'warning',
  cancelled: 'default',
};

function Status({ status }: { status: Evaluation['status'] }) {
  const { t } = useTranslation();
  return <Tag color={colors[status]}>{t(`modelEval.status.${status}`)}</Tag>;
}

export function Exclusions({ data }: { data: Pick<Evaluation, 'exclusions'> }) {
  const { t } = useTranslation();
  return (
    <>
      {Object.entries(data.exclusions).map(([reason, count]) => (
        <span key={reason}>
          {t(`training.reasons.${reason as Exclusion}`)} {count}
        </span>
      ))}
    </>
  );
}

interface HistoryProps {
  line: BusinessLine;
  selected?: number;
  onSelect: (id: number) => void;
}

function HistoryList({ line, selected, onSelect }: HistoryProps) {
  const { t } = useTranslation();
  const [page, setPage] = useState(1);
  const history = useModelHistory(line, page);
  const data = history.data;
  if (history.error) return <LoadError error={history.error} retry={history.refetch} />;
  if (!data) return <Spin />;
  return (
    <>
      <div className={`${training.history} ${styles.history}`}>
        {data.items.map((run) => (
          <button
            type="button"
            key={run.id}
            aria-current={run.id === selected ? 'page' : undefined}
            onClick={() => onSelect(run.id)}
          >
            <strong>
              {t('modelEval.task', { id: run.id })} <Status status={run.status} />
            </strong>
            <time dateTime={run.created_at}>{dayjs(run.created_at).format('MM-DD HH:mm')}</time>
            <span>
              #{run.bundle.id} · {shortVersion(run.bundle.sha256)} · {run.completed}/{run.eligible}
            </span>
            <small>
              {t('modelEval.dataset')} · {shortVersion(run.dataset_version)}
            </small>
            <ChevronRight aria-hidden size={16} />
          </button>
        ))}
      </div>
      <Pagination
        current={page}
        pageSize={data.page_size}
        total={data.total}
        size="small"
        hideOnSinglePage
        showSizeChanger={false}
        onChange={setPage}
      />
    </>
  );
}

export function RunHistory({ line, selected, onSelect }: HistoryProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button icon={<History size={15} />} onClick={() => setOpen(true)}>
        {t('modelEval.history')}
      </Button>
      <Modal
        title={t(`datasets.${line}`) + ' · ' + t('modelEval.history')}
        open={open}
        onCancel={() => setOpen(false)}
        destroyOnHidden
        width={500}
        footer={null}
      >
        <HistoryList
          line={line}
          selected={selected}
          onSelect={(id) => {
            setOpen(false);
            onSelect(id);
          }}
        />
      </Modal>
    </>
  );
}

function download(run: EvaluationDetail) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(run, null, 2)], { type: 'application/json' }),
  );
  const link = document.createElement('a');
  link.href = url;
  link.download = run.bundle.business_line + '-evaluation-' + run.id + '.json';
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function BatchList({ run }: { run: EvaluationDetail }) {
  const { t } = useTranslation();
  // Balance wide rows so a short last batch doesn't end up on a line of its own.
  const count = run.batches.length;
  const columns = Math.ceil(count / Math.max(1, Math.ceil(count / 8)));
  return (
    <div className={styles.batches} style={{ '--columns': columns } as CSSProperties}>
      {run.batches.map((batch) => (
        <div
          key={batch.number}
          data-failed={!!batch.failed}
          data-done={batch.completed === batch.total}
          aria-current={
            batch.number === run.current_batch && run.status === 'running' ? 'step' : undefined
          }
        >
          <span>{t('modelEval.batch', { id: batch.number })}</span>
          <strong>
            {batch.completed} / {batch.total}
          </strong>
          {!!batch.failed && <small>{t('modelEval.failedCount', { amount: batch.failed })}</small>}
        </div>
      ))}
    </div>
  );
}

export function CurrentRun({
  run,
  currentVersion,
  selectedBundleId,
}: {
  run: EvaluationDetail;
  currentVersion?: string;
  selectedBundleId?: number;
}) {
  const { t } = useTranslation();
  const line = run.bundle.business_line;
  const action = useModelAction(line);
  const complete = run.status === 'completed' && run.report;
  const active = run.status === 'running';
  const [expanded, setExpanded] = useState(false);
  return (
    <Panel index={1} className={styles.panel}>
      <div className={styles.header}>
        <div className={styles.actions}>
          <h2>{t('modelEval.task', { id: run.id })}</h2>
          <Status status={run.status} />
          <time className={styles.note} dateTime={run.created_at}>
            {dayjs(run.created_at).format('YYYY-MM-DD HH:mm')}
          </time>
        </div>
        <div className={styles.actions}>
          {complete ? (
            <>
              <Propose run={run} />
              <Button type="text" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
                {t(expanded ? 'modelEval.hideBatches' : 'modelEval.batches')}
              </Button>
              <Button icon={<Download size={15} />} onClick={() => download(run)}>
                {t('modelEval.download')}
              </Button>
            </>
          ) : active ? (
            <Popconfirm
              title={t('modelEval.confirmStop')}
              okText={t('modelEval.cancel')}
              cancelText={t('modelEval.keep')}
              okButtonProps={{ danger: true }}
              onConfirm={() => action.mutate({ action: 'cancel', id: run.id })}
            >
              <Button danger loading={action.isPending} icon={<Square size={13} />}>
                {t('modelEval.cancel')}
              </Button>
            </Popconfirm>
          ) : (
            run.status !== 'completed' && (
              <Button
                type="primary"
                loading={action.isPending}
                icon={<RotateCcw size={15} />}
                onClick={() => action.mutate({ action: 'resume', id: run.id })}
              >
                {t(run.status === 'failed' ? 'modelEval.retry' : 'modelEval.resume')}
              </Button>
            )
          )}
        </div>
      </div>
      <div className={styles.metadata}>
        <span>
          {t('training.modelVersion')} #{run.bundle.id} ·{' '}
          <Typography.Text title={run.bundle.sha256} copyable={{ text: run.bundle.sha256 }}>
            {shortVersion(run.bundle.sha256)}
          </Typography.Text>
        </span>
        <Link
          to={trainingUrl({
            business_line: line,
            view: 'exports',
            batch_id: run.bundle.training_export_id,
          })}
        >
          {t('training.batch', { id: run.bundle.training_export_id })}
        </Link>
        <span>
          {t('modelEval.dataset')}{' '}
          <Typography.Text title={run.dataset_version} copyable={{ text: run.dataset_version }}>
            {shortVersion(run.dataset_version)}
          </Typography.Text>
        </span>
        {selectedBundleId && selectedBundleId !== run.bundle.id && (
          <Tag color="gold">{t('modelEval.otherBundle')}</Tag>
        )}
        {currentVersion && run.dataset_version !== currentVersion && (
          <Tag color="gold">{t('modelEval.older')}</Tag>
        )}
      </div>
      <div className={styles.progress} role="status">
        <strong>
          {run.completed} / {run.eligible}
        </strong>
        <span>
          {t('modelEval.progress', { current: run.current_batch, total: run.total_batches })}
        </span>
        <div className={styles.bar} data-done={!!complete} data-error={run.status === 'failed'}>
          <span style={{ width: run.percentage + '%' }} />
        </div>
        <strong>{run.percentage}%</strong>
      </div>
      {run.reason && (
        <Alert
          showIcon
          type={run.status === 'failed' ? 'error' : 'warning'}
          title={describeDetailCode(run.reason, t)}
        />
      )}
      {action.error && <Alert showIcon type="error" title={describeError(action.error, t)} />}
      {(!complete || expanded) && (
        <>
          <div className={styles.metadata}>
            <span>{t('modelEval.runSize', { total: run.total, eligible: run.eligible })}</span>
            <Exclusions data={run} />
            <span>
              {t('modelEval.runLimits', { size: run.batch_size, concurrency: run.concurrency })}
            </span>
          </div>
          <BatchList run={run} />
        </>
      )}
      {complete && <Scores run={run} report={complete} />}
    </Panel>
  );
}
