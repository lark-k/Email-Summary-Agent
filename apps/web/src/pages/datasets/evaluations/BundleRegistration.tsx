import { Alert, App, Button, Input, Modal, Select, Spin } from 'antd';
import dayjs from 'dayjs';
import { FileUp, PackagePlus } from 'lucide-react';
import { useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { BusinessLine } from '@/api/annotations';
import { type Bundle, useRegisterBundle, useTrainingBatches } from '@/api/modelEvaluations';
import { describeError } from '@/app/errorMessage';

import { LoadError } from '../shared';
import { shortVersion, trainingUrl } from '../trainingState';
import styles from './Evaluations.module.css';

interface Props {
  line: BusinessLine;
  onReady: (bundle: Bundle) => void;
  inline: boolean;
}

export function BundleRegistration({ line, onReady, inline }: Props) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const upload = useRegisterBundle(line);
  const { message } = App.useApp();
  const done = (bundle: Bundle) => {
    setOpen(false);
    onReady(bundle);
    void message.success(t('modelEval.registered', { id: bundle.id }));
    upload.reset();
  };
  const form = <RegistrationForm line={line} upload={upload} onReady={done} />;
  if (inline) return form;
  return (
    <>
      <Button icon={<PackagePlus size={16} />} onClick={() => setOpen(true)}>
        {t('modelEval.register')}
      </Button>
      <Modal
        title={t('modelEval.registerFor', { line: t(`datasets.${line}`) })}
        open={open}
        width={540}
        footer={null}
        destroyOnHidden
        closable={!upload.isPending}
        keyboard={!upload.isPending}
        onCancel={() => {
          if (!upload.isPending) {
            setOpen(false);
            upload.reset();
          }
        }}
      >
        {form}
      </Modal>
    </>
  );
}

function RegistrationForm({
  line,
  onReady,
  upload,
}: Omit<Props, 'inline'> & {
  upload: ReturnType<typeof useRegisterBundle>;
}) {
  const { t } = useTranslation();
  const id = useId();
  const batches = useTrainingBatches(line);
  const fileInput = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File>();
  const [time, setTime] = useState('');
  const [batchId, setBatchId] = useState<number>();
  const [invalid, setInvalid] = useState(false);
  const selected = batches.data?.find((batch) => batch.id === batchId);
  if (batches.error) return <LoadError error={batches.error} retry={batches.refetch} />;
  if (!batches.data) return <Spin />;
  if (!batches.data.length)
    return (
      <div className={styles.setup}>
        {t('modelEval.needExport')}
        <Link to={trainingUrl({ business_line: line, view: 'exports' })}>
          {t('training.exports')}
        </Link>
      </div>
    );
  return (
    <div className={styles.registration}>
      <p className={styles.note}>{t('modelEval.uploadHint')}</p>
      <div className={styles.uploadGrid}>
        <div className={styles.field}>
          <span>{t('modelEval.package')}</span>
          <input
            hidden
            type="file"
            ref={fileInput}
            accept=".npz"
            aria-label={t('modelEval.file')}
            onChange={(event) => {
              const next = event.target.files?.[0];
              if (!next) return;
              event.target.value = '';
              upload.reset();
              const valid =
                /\.npz$/i.test(next.name) && next.size > 0 && next.size <= 256 * 1024 ** 2;
              setInvalid(!valid);
              setFile(valid ? next : undefined);
              setTime(valid ? dayjs(next.lastModified).format('YYYY-MM-DDTHH:mm') : '');
            }}
          />
          <Button
            className={styles.choose}
            icon={<FileUp size={16} />}
            disabled={upload.isPending}
            title={file?.name}
            onClick={() => fileInput.current?.click()}
          >
            {file?.name ?? t('modelEval.file')}
          </Button>
        </div>
        <div className={styles.field}>
          <label htmlFor={id + '-batch'}>{t('modelEval.source')}</label>
          <Select<number>
            id={id + '-batch'}
            placeholder={t('modelEval.chooseBatch')}
            value={batchId}
            disabled={upload.isPending}
            onChange={(id) => {
              setBatchId(id);
              upload.reset();
            }}
            options={batches.data.map((batch) => ({
              value: batch.id,
              label:
                '#' +
                batch.id +
                ' · ' +
                dayjs(batch.created_at).format('MM-DD HH:mm') +
                ' · ' +
                batch.included,
            }))}
            popupRender={(menu) => (
              <>
                {menu}
                {batches.hasNextPage && (
                  <Button
                    type="text"
                    block
                    loading={batches.isFetchingNextPage}
                    onClick={() => void batches.fetchNextPage()}
                  >
                    {t('modelEval.more')}
                  </Button>
                )}
              </>
            )}
          />
        </div>
        <div className={styles.field}>
          <label htmlFor={id + '-time'}>{t('modelEval.trainedAt')}</label>
          <Input
            id={id + '-time'}
            type="datetime-local"
            value={time}
            disabled={upload.isPending}
            onChange={(event) => {
              setTime(event.target.value);
              upload.reset();
            }}
          />
        </div>
        <Button
          type="primary"
          icon={<PackagePlus size={16} />}
          loading={upload.isPending}
          disabled={!file || !selected || !dayjs(time).isValid()}
          onClick={() => {
            if (file && selected)
              upload.mutate(
                {
                  file,
                  training_export_id: selected.id,
                  trained_at: dayjs(time).toISOString(),
                },
                { onSuccess: onReady },
              );
          }}
        >
          {t(upload.isPending ? 'modelEval.uploading' : 'modelEval.register')}
        </Button>
      </div>
      {selected && (
        <span className={styles.note}>
          {t('training.version')} · {shortVersion(selected.data_version)}
        </span>
      )}
      {invalid && <Alert showIcon type="warning" title={t('modelEval.fileSize')} />}
      {upload.error && <Alert showIcon type="error" title={describeError(upload.error, t)} />}
    </div>
  );
}
