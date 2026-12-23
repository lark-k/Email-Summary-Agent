import { Alert, Button, InputNumber, Select, Spin, Typography } from 'antd';
import dayjs from 'dayjs';
import { ArrowLeft, Download, Play, ShieldCheck } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useSearchParams } from 'react-router';

import type { BusinessLine } from '@/api/annotations';
import { useDeployment, useVersions } from '@/api/modelComparison';
import {
  type Bundle,
  type Estimate,
  type Evaluation,
  useBundles,
  useModelAction,
  useModelDetail,
  useModelEstimate,
  useModelHistory,
} from '@/api/modelEvaluations';
import { describeError } from '@/app/errorMessage';
import { PageHeader } from '@/components/PageHeader';
import { Panel } from '@/components/Panel';

import { datasetUrl, evaluationUrl, positiveId, readFilters, useDisplay } from '../datasetState';
import { LineSwitch, LoadError } from '../shared';
import { shortVersion, trainingUrl } from '../trainingState';
import { BundleRegistration } from './BundleRegistration';
import { LiveModels } from './LiveModels';
import { CurrentRun, Exclusions, RunHistory } from './RunProgress';
import { EvaluationCoverage } from './Scores';
import styles from './Evaluations.module.css';

export function ModelEvaluations() {
  const [params] = useSearchParams();
  const { business_line: line } = readFilters(params);
  return <Workspace key={line} line={line} jobId={positiveId(params.get('job_id'))} />;
}

function Workspace({ line, jobId }: { line: BusinessLine; jobId?: number }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const deployment = useDeployment();
  const [source, setSource] = useState<number>();
  const current = useModelEstimate(line);
  const archive = useModelEstimate(line, source, !!source);
  const estimate = source ? archive : current;
  const versions = useVersions(line);
  const past = new Map(
    versions.data
      ?.filter((item) => item.dataset_version !== current.data?.dataset_version)
      .map((item) => [item.dataset_version, item]),
  );
  const bundles = useBundles(line);
  const history = useModelHistory(line);
  const detail = useModelDetail(jobId ?? history.data?.items[0]?.id);
  const run = !detail.error && detail.data?.bundle.business_line === line ? detail.data : undefined;
  const [selected, setSelected] = useState<Bundle>();
  const chooseRun = (id: number) => {
    setSelected(undefined);
    void navigate(evaluationUrl(line, id));
  };
  // Restore the limits of an explicit or unfinished run. A fresh visit after
  // completion uses the deployment defaults for the next evaluation.
  const pinned = jobId || run?.status !== 'completed' ? run : undefined;
  const preview = estimate.error ? undefined : estimate.data;
  const options = bundles.error ? undefined : bundles.data;
  const noHistory = history.data?.total === 0 && !jobId;
  const loadingRun = history.isPending || (detail.isFetching && !detail.data);
  const runAnchor = useRef<HTMLDivElement>(null);
  const displayed = useRef<number>(undefined);
  const loading = loadingRun || deployment.isPending || estimate.isPending || bundles.isPending;
  const runId = run?.id;
  useEffect(() => {
    if (loading || !runId || displayed.current === runId) return;
    displayed.current = runId;
    // Navigating back to the report or opening a task link should land on the
    // task. Polling and changing the report tab must not interrupt reading.
    const node = runAnchor.current;
    if (jobId !== runId || !node) return;
    const reveal = () => node.scrollIntoView?.({ block: 'start' });
    reveal();
    // A combined report grows once its second result has loaded.
    const observer = new ResizeObserver(() => {
      if (node.getBoundingClientRect().top > 80) reveal();
      if (node.getBoundingClientRect().top <= 80) observer.disconnect();
    });
    observer.observe(node);
    const timer = window.setTimeout(() => observer.disconnect(), 1500);
    return () => {
      window.clearTimeout(timer);
      observer.disconnect();
    };
  }, [jobId, loading, runId]);
  return (
    <>
      <PageHeader
        title={t('modelEval.title')}
        description={t('modelEval.description')}
        extra={
          <>
            <Button
              icon={<ArrowLeft size={15} />}
              onClick={() => navigate(datasetUrl({ business_line: line, dataset: 'eval' }))}
            >
              {t('training.back')}
            </Button>
            <Button
              icon={<Download size={15} />}
              onClick={() => navigate(trainingUrl({ business_line: line, view: 'exports' }))}
            >
              {t('training.exports')}
            </Button>
          </>
        }
      />
      <div className={styles.workspace}>
        {deployment.error ? (
          <LoadError error={deployment.error} retry={deployment.refetch} />
        ) : (
          deployment.data && <LiveModels data={deployment.data} />
        )}
        <Panel index={0} className={styles.panel}>
          <div className={styles.header}>
            <LineSwitch
              line={line}
              onChange={(next) => navigate(evaluationUrl(next), { flushSync: true })}
            />
            <div className={styles.actions}>
              {(past.size > 0 || source !== undefined) && (
                <Select<number>
                  aria-label={t('modelEval.dataset')}
                  value={source ?? 0}
                  style={{ width: 240, maxWidth: '100%' }}
                  onChange={(value) => setSource(value || undefined)}
                  options={[
                    { value: 0, label: t('comparison.currentSet') },
                    ...Array.from(past.values())
                      .reverse()
                      .map((item) => ({
                        label: shortVersion(item.dataset_version) + ' · ' + item.eligible,
                        value: item.id,
                        title: item.dataset_version,
                      })),
                  ]}
                />
              )}
              {!!options?.length && preview?.classifier_configured && (
                <BundleRegistration line={line} inline={false} onReady={setSelected} />
              )}
              {!!history.data?.total && (
                <RunHistory line={line} selected={run?.id} onSelect={chooseRun} />
              )}
            </div>
          </div>
          {estimate.error && <LoadError error={estimate.error} retry={estimate.refetch} />}
          {bundles.error && <LoadError error={bundles.error} retry={bundles.refetch} />}
          {(estimate.isPending || bundles.isPending || loadingRun) && <Spin />}
          {preview && <Population line={line} data={preview} archived={!!source} />}
          {preview && !preview.classifier_configured && (
            <Alert showIcon type="info" title={t('modelEval.notConfigured')} />
          )}
          {preview?.classifier_configured &&
            !loadingRun &&
            options &&
            (options[0] ? (
              <Launch
                key={pinned?.id}
                line={line}
                data={preview}
                source={source}
                bundles={bundles}
                selected={selected ?? run?.bundle ?? options[0]}
                onSelect={setSelected}
                onStart={chooseRun}
                run={pinned}
              />
            ) : (
              <BundleRegistration line={line} inline onReady={setSelected} />
            ))}
        </Panel>
        {history.error && <LoadError error={history.error} retry={history.refetch} />}
        {detail.error && <LoadError error={detail.error} retry={detail.refetch} />}
        {detail.data && detail.data.bundle.business_line !== line && (
          <Alert
            type="warning"
            showIcon
            title={t('errors.details.evaluation_bundle_mismatch')}
            action={<Link to={evaluationUrl(line)}>{t('modelEval.latestRun')}</Link>}
          />
        )}
        {run && (
          <div ref={runAnchor} className={styles.runAnchor}>
            <CurrentRun
              key={run.id}
              run={run}
              currentVersion={current.data?.dataset_version}
              selectedBundleId={selected?.id}
            />
          </div>
        )}
        {noHistory && !source && <EvaluationCoverage line={line} />}
      </div>
    </>
  );
}

function Population({
  line,
  data,
  archived,
}: {
  line: BusinessLine;
  data: Estimate;
  archived: boolean;
}) {
  const { t } = useTranslation();
  const { format, percent } = useDisplay(line);
  const share = data.total ? data.eligible / data.total : 0;
  return (
    <>
      <div className={styles.population}>
        <div>
          <span>{t('modelEval.eligible')}</span>
          {archived ? (
            <span>
              <strong>{format(data.eligible)}</strong> / {format(data.total)}
            </span>
          ) : (
            <Link to={datasetUrl({ business_line: line, dataset: 'eval', usable: true })}>
              <strong>{format(data.eligible)}</strong> / {format(data.total)}
            </Link>
          )}
        </div>
        <div className={styles.distribution}>
          <div className={styles.bar}>
            <span style={{ width: share * 100 + '%' }} />
          </div>
          <div className={styles.spread}>
            <span>{t('modelEval.share', { share: percent(share) })}</span>
            <Exclusions data={data} />
          </div>
        </div>
        <div>
          <span>{t('modelEval.dataset')}</span>
          <Typography.Text title={data.dataset_version} copyable={{ text: data.dataset_version }}>
            <span className={styles.fullVersion}>{shortVersion(data.dataset_version)}</span>
            <span className={styles.compactVersion}>{data.dataset_version.slice(0, 8)}…</span>
          </Typography.Text>
        </div>
      </div>
      {archived && <p className={styles.note}>{t('comparison.archive')}</p>}
      {!data.eligible && (
        <Alert
          type="warning"
          showIcon
          title={t(data.total ? 'errors.details.no_evaluation_examples' : 'modelEval.noCases')}
        />
      )}
    </>
  );
}

function Launch({
  line,
  data,
  source,
  bundles,
  selected,
  onSelect,
  onStart,
  run,
}: {
  line: BusinessLine;
  data: Estimate;
  source?: number;
  bundles: ReturnType<typeof useBundles>;
  selected: Bundle;
  onSelect: (bundle: Bundle) => void;
  onStart: (id: number) => void;
  run?: Evaluation;
}) {
  const { t } = useTranslation();
  const id = useId();
  const [draftBatch, setBatch] = useState<number | null>(run?.batch_size ?? data.batch_size);
  const [draftConcurrency, setConcurrency] = useState<number | null>(
    run?.concurrency ?? data.concurrency,
  );
  const action = useModelAction(line);
  const sameRun =
    run?.status === 'running' &&
    run.bundle.id === selected.id &&
    run.dataset_version === data.dataset_version;
  const batch = sameRun ? run.batch_size : draftBatch;
  const concurrency = sameRun ? run.concurrency : draftConcurrency;
  const valid =
    batch && batch > 0 && batch <= 1000 && concurrency && concurrency > 0 && concurrency <= 32;
  const submit = () => {
    if (batch && concurrency && valid)
      action.mutate(
        {
          action: 'start',
          source_id: source,
          bundle_id: selected.id,
          dataset_version: data.dataset_version,
          batch_size: batch,
          concurrency,
        },
        { onSuccess: (run) => onStart(run.id) },
      );
  };
  return (
    <>
      <div className={styles.launch}>
        <div className={styles.field}>
          <label htmlFor={id + '-bundle'}>{t('training.modelVersion')}</label>
          <Select<number>
            id={id + '-bundle'}
            value={selected.id}
            labelRender={() => (
              <span title={selected.sha256}>
                #{selected.id} · {shortVersion(selected.sha256)}
                <span className={styles.fullVersion}>
                  {' '}
                  · {dayjs(selected.trained_at).format('YYYY-MM-DD HH:mm')}
                </span>
              </span>
            )}
            disabled={action.isPending}
            onChange={(value) => {
              const bundle = bundles.data?.find((item) => item.id === value);
              if (bundle) {
                onSelect(bundle);
                action.reset();
              }
            }}
            options={bundles.data?.map((bundle) => ({
              value: bundle.id,
              title: bundle.sha256,
              label: `#${bundle.id} · ${shortVersion(bundle.sha256)} · ${dayjs(bundle.trained_at).format('YYYY-MM-DD HH:mm')}`,
            }))}
            popupRender={(menu) => (
              <>
                {menu}
                {bundles.hasNextPage && (
                  <Button
                    type="text"
                    block
                    loading={bundles.isFetchingNextPage}
                    onClick={() => void bundles.fetchNextPage()}
                  >
                    {t('modelEval.more')}
                  </Button>
                )}
              </>
            )}
          />
        </div>
        <div className={styles.field}>
          <label htmlFor={id + '-size'}>{t('modelEval.batchSize')}</label>
          <InputNumber
            id={id + '-size'}
            disabled={sameRun || action.isPending}
            min={1}
            max={1000}
            precision={0}
            value={batch}
            onChange={setBatch}
          />
        </div>
        <div className={styles.field}>
          <label htmlFor={id + '-threads'}>{t('modelEval.concurrency')}</label>
          <InputNumber
            id={id + '-threads'}
            disabled={sameRun || action.isPending}
            min={1}
            max={32}
            precision={0}
            value={concurrency}
            onChange={setConcurrency}
          />
        </div>
        <Button
          type="primary"
          loading={action.isPending}
          icon={<Play size={15} />}
          disabled={!valid || !data.eligible || sameRun}
          onClick={submit}
        >
          {sameRun ? t('modelEval.status.running') : t('modelEval.start')}
        </Button>
      </div>
      <div className={styles.spread}>
        <div className={styles.metadata}>
          <span className={styles.compactVersion}>
            {t('modelEval.trainedAt')} · {dayjs(selected.trained_at).format('YYYY-MM-DD HH:mm')}
          </span>
          <Link
            to={trainingUrl({
              business_line: line,
              view: 'exports',
              batch_id: selected.training_export_id,
            })}
          >
            {t('training.batch', { id: selected.training_export_id })}
          </Link>
          {selected.training_verified ? (
            <span className={styles.verified}>
              <ShieldCheck size={14} />
              {t('modelEval.verified')}
            </span>
          ) : (
            <span>{t('modelEval.declared')}</span>
          )}
          <Typography.Text title={selected.sha256} copyable={{ text: selected.sha256 }}>
            SHA-256
          </Typography.Text>
        </div>
        {!!data.eligible && !!batch && valid && (
          <span>
            {t('modelEval.plan', {
              batchCount: Math.ceil(data.eligible / batch),
              last: data.eligible % batch || batch,
            })}
          </span>
        )}
      </div>
      {action.error && <Alert showIcon type="error" title={describeError(action.error, t)} />}
    </>
  );
}
