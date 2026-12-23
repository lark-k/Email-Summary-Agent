import { App, Button, Drawer, Empty, Modal, Pagination, Spin, Typography } from 'antd';
import dayjs from 'dayjs';
import { ArrowLeft, ChevronRight, Download, FileText, History } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';

import type { BusinessLine } from '@/api/annotations';
import { type Selection, useExportHistory, useTrainingDownload } from '@/api/trainingExports';

import { useDisplay } from './datasetState';
import { LoadError } from './shared';
import { shortVersion, trainingUrl } from './trainingState';
import common from './Datasets.module.css';
import styles from './Training.module.css';

function BatchHistory({
  line,
  selected,
  onSelect,
}: {
  line: BusinessLine;
  selected?: number;
  onSelect: (id: number) => void;
}) {
  const { t } = useTranslation();
  const { format } = useDisplay(line);
  const [page, setPage] = useState(1);
  const { data, error, refetch } = useExportHistory(line, page);
  if (error) return <LoadError error={error} retry={refetch} />;
  if (!data) return <Spin />;
  if (!data.total)
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('training.noBatches')} />;
  return (
    <>
      <p className={styles.hint}>{t('training.historyNote')}</p>
      <div className={styles.history}>
        {data.items.map((batch) => (
          <button
            type="button"
            key={batch.id}
            aria-current={selected === batch.id ? 'page' : undefined}
            onClick={() => onSelect(batch.id)}
          >
            <strong>{t('training.batch', { id: batch.id })}</strong>
            <time dateTime={batch.created_at}>
              {dayjs(batch.created_at).format('YYYY-MM-DD HH:mm')}
            </time>
            <span>
              {t('training.historyCounts', {
                included: format(batch.included),
                excluded: format(batch.excluded),
                priority: format(batch.priority),
              })}
            </span>
            <small>
              {t('training.version')} · {shortVersion(batch.data_version)}
            </small>
            <ChevronRight aria-hidden size={16} />
          </button>
        ))}
      </div>
      <Pagination
        current={page}
        total={data.total}
        pageSize={data.page_size}
        onChange={setPage}
        size="small"
        showSizeChanger={false}
        hideOnSinglePage
      />
    </>
  );
}

interface ActionProps {
  line: BusinessLine;
  batchId?: number;
  data?: Selection;
}

export function ExportActions({ line, batchId, data }: ActionProps) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const { format } = useDisplay(line);
  const navigate = useNavigate();
  const [history, setHistory] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const download = useTrainingDownload(line);
  const go = (id?: number) => {
    setHistory(false);
    void navigate(trainingUrl({ business_line: line, view: 'exports', batch_id: id }));
  };
  const launch = (type: 'create' | 'file' | 'manifest') => {
    const action =
      type === 'create' ? ({ type } as const) : batchId ? { type, batch: batchId } : null;
    if (!action) return;
    download.mutate(action, {
      onSuccess: (id) => {
        if (type === 'create') {
          setConfirm(false);
          go(id);
          void message.success(t('training.created', { id }));
        }
      },
      onError: () => setConfirm(false),
    });
  };
  const busy = (type: 'create' | 'file' | 'manifest') =>
    download.isPending && download.variables?.type === type;
  return (
    <div className={styles.actions}>
      {batchId && (
        <Button type="text" icon={<ArrowLeft size={15} />} onClick={() => go()}>
          {t('training.preview')}
        </Button>
      )}
      <Button icon={<History size={15} />} onClick={() => setHistory(true)}>
        {t('training.history')}
      </Button>
      {batchId && (
        <Button
          icon={<FileText size={15} />}
          loading={busy('manifest')}
          disabled={download.isPending || !data}
          onClick={() => launch('manifest')}
        >
          {t('training.manifest')}
        </Button>
      )}
      <Button
        type="primary"
        icon={<Download size={15} />}
        disabled={!data?.included || download.isPending}
        loading={busy(batchId ? 'file' : 'create')}
        onClick={() => (batchId ? launch('file') : setConfirm(true))}
      >
        {t(batchId ? 'training.redownload' : 'training.download')}
      </Button>
      <Drawer
        open={history}
        onClose={() => setHistory(false)}
        destroyOnHidden
        size={480}
        title={`${t(`datasets.${line}`)} · ${t('training.history')}`}
      >
        <BatchHistory line={line} selected={batchId} onSelect={go} />
      </Drawer>
      <Modal
        title={t('training.confirmTitle', { line: t(`datasets.${line}`) })}
        open={confirm}
        onCancel={() => setConfirm(false)}
        onOk={() => launch('create')}
        okText={t('training.confirm')}
        okButtonProps={{ disabled: !data?.included }}
        confirmLoading={busy('create')}
        closable={!download.isPending}
        cancelButtonProps={{ disabled: download.isPending }}
      >
        {data && (
          <p>
            {t('training.confirmCount', {
              included: format(data.included),
              priority: format(data.priority),
            })}
          </p>
        )}
        <p className={styles.hint}>{t('training.confirmNote')}</p>
      </Modal>
    </div>
  );
}

export function ExportScope({ data, line }: { data: Selection; line: BusinessLine }) {
  const { t } = useTranslation();
  const { format } = useDisplay(line);
  const { batch, included, priority, reasons } = data;
  const excluded = Object.values(reasons).reduce((n, v) => n + v, 0);
  return (
    <div className={`${common.report} ${styles.scope}`}>
      {batch ? (
        <>
          <strong>{t('training.batch', { id: batch.id })}</strong>
          <time dateTime={batch.created_at}>
            {dayjs(batch.created_at).format('YYYY-MM-DD HH:mm')}
          </time>
          <span>
            {t('training.version')}{' '}
            <Typography.Text title={batch.data_version} copyable={{ text: batch.data_version }}>
              {shortVersion(batch.data_version)}
            </Typography.Text>
          </span>
          <span>{t('training.historyNote')}</span>
        </>
      ) : (
        <>
          <strong>{t('training.preview')}</strong>
          <span>
            {included
              ? t(priority ? 'training.previewNote' : 'training.noPriority', {
                  included: format(included),
                  excluded: format(excluded),
                  priority: format(priority),
                })
              : t('training.noEligible')}
          </span>
        </>
      )}
    </div>
  );
}
