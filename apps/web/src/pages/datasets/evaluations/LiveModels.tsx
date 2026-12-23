import { Button, Drawer, Segmented, Tag, Typography } from 'antd';
import dayjs from 'dayjs';
import { ArrowUpRight, CheckCircle2, KeyRound, Layers3 } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { BusinessLine } from '@/api/annotations';
import { useDatasetSummary } from '@/api/datasets';
import {
  type Deployment,
  type LicenseBaseline,
  type PlatformBaseline,
  type Stage,
  useVersions,
} from '@/api/modelComparison';
import { type Bundle, useModelEstimate } from '@/api/modelEvaluations';
import type { Workflow, WorkflowModel } from '@/api/settings';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';

import { evaluationUrl, useDisplay } from '../datasetState';
import { shortVersion, trainingUrl } from '../trainingState';
import { ClassTable, Confusion, StagePicker } from './ScoreTables';
import { ReleaseActions } from './Release';
import styles from './Evaluations.module.css';
import ui from './Reports.module.css';

function Digest({ value, full = false }: { value: string; full?: boolean }) {
  return (
    <Typography.Text className={ui.digest} title={value} copyable={{ text: value }}>
      {full ? value : shortVersion(value)}
    </Typography.Text>
  );
}

function CurrentReport({
  bundle,
  line,
  onOpen,
}: {
  bundle?: Bundle;
  line: BusinessLine;
  onOpen: () => void;
}) {
  const { t } = useTranslation();
  const current = useModelEstimate(line, undefined, !!bundle);
  const versions = useVersions(line, !!bundle);
  if (!bundle) return <span>{t('comparison.noReport')}</span>;
  if (current.error || versions.error) return <span>{t('comparison.noStatus')}</span>;
  if (current.isPending || versions.isPending) return <span>{t('optimization.loading')}</span>;
  const report = versions.data?.findLast(
    (v) => v.bundle.sha256 === bundle.sha256 && v.dataset_version === current.data.dataset_version,
  );
  return report ? (
    <Link to={evaluationUrl(line, report.id)} onClick={onOpen}>
      {t('comparison.currentReport', { id: report.id })}
    </Link>
  ) : (
    <span>{t('comparison.noReport')}</span>
  );
}

function ModelInfo({
  model,
  bundle,
  line,
  onOpen,
}: {
  model: WorkflowModel;
  bundle?: Bundle;
  line: BusinessLine;
  onOpen: () => void;
}) {
  const { t } = useTranslation();
  return (
    <dl className={ui.specs}>
      <div>
        <dt>{t('comparison.model')}</dt>
        <dd>
          {model.provider === 'f94'
            ? t(line === 'platform' ? 'comparison.platformModel' : 'comparison.licenseModel')
            : model.provider.toUpperCase()}
          {' · '}
          {model.languages.map((l) => l.toUpperCase()).join(' / ')}
        </dd>
      </div>
      <div>
        <dt>{model.provider === 'f94' ? 'SHA-256' : t('training.modelVersion')}</dt>
        <dd>
          <Digest value={model.version} full />
        </dd>
      </div>
      {model.provider === 'f94' && (
        <div>
          <dt>{t('modelEval.package')}</dt>
          <dd>
            {t(model.registered ? 'comparison.registry' : 'comparison.installed')}
            {' · '}
            {bundle ? t('modelEval.registered', { id: bundle.id }) : t('comparison.unregistered')}
          </dd>
        </div>
      )}
      <div>
        <dt>{t('modelEval.source')}</dt>
        <dd>
          {bundle ? (
            <>
              <Link
                to={trainingUrl({
                  business_line: line,
                  view: 'exports',
                  batch_id: bundle.training_export_id,
                })}
              >
                {t('training.batch', { id: bundle.training_export_id })}
              </Link>
              {' · '}
              {t(bundle.training_verified ? 'modelEval.verified' : 'modelEval.declared')}
              {' · '}
              {dayjs(bundle.trained_at).format('YYYY-MM-DD HH:mm')}
            </>
          ) : (
            t('comparison.noExport')
          )}
        </dd>
      </div>
      <div>
        <dt>{t('comparison.currentSet')}</dt>
        <dd>
          <CurrentReport bundle={bundle} line={line} onOpen={onOpen} />
        </dd>
      </div>
    </dl>
  );
}

function Policy({ line, workflow }: { line: BusinessLine; workflow: Workflow }) {
  const { t } = useTranslation();
  const { data } = useDatasetSummary(line);
  const { category, percent } = useDisplay(line, data?.categories);
  const {
    review,
    thresholds,
    probability_thresholds: probabilities,
    fit_threshold: fit,
    sample_rate: sample,
  } = workflow;
  const fitted = workflow.models.some((model) => model.provider === 'f94');
  return (
    <>
      <p className={styles.note}>
        {t(line === 'platform' ? 'workflow.platformHint' : 'workflow.licenseHint')}
      </p>
      <dl className={`${ui.specs} ${ui.policy}`}>
        <div>
          <dt>{t('workflow.strategy')}</dt>
          <dd>{t(`workflow.strategyNames.${workflow.strategy}`)}</dd>
        </div>
        {line === 'platform' && fit !== undefined && (
          <div>
            <dt>{t('workflow.fit')}</dt>
            <dd>{percent(fit)}</dd>
          </div>
        )}
        {line === 'platform' && fitted && sample !== undefined && (
          <div>
            <dt>{t('workflow.sample')}</dt>
            <dd>{percent(sample)}</dd>
          </div>
        )}
        {line === 'license' && fitted && (
          <>
            <div>
              <dt>{t('comparison.renewal')}</dt>
              <dd>{workflow.renewal_cut?.toFixed(2)}</dd>
            </div>
            <div>
              <dt>{t('comparison.specialist')}</dt>
              <dd>&gt; {workflow.specialist_cut}</dd>
            </div>
          </>
        )}
        <div>
          <dt>{t('workflow.review')}</dt>
          <dd>{review.length ? review.map(category).join(' · ') : t('workflow.none')}</dd>
        </div>
        <div>
          <dt>{t('workflow.thresholds')}</dt>
          <dd>
            {[
              ...Object.entries(thresholds).map(
                ([code, n]) => category(code) + ' ' + (line === 'platform' ? percent(n) : n),
              ),
              ...Object.entries(probabilities ?? {}).map(
                ([code, n]) => category(code) + ' ' + percent(n),
              ),
            ].join(' · ') || t('workflow.none')}
          </dd>
        </div>
      </dl>
    </>
  );
}

function HistoricalScores({
  line,
  baseline,
}: {
  line: BusinessLine;
  baseline: PlatformBaseline | LicenseBaseline;
}) {
  const { t } = useTranslation();
  const [stage, setStage] = useState<Stage>('latest');
  const [grouped, setGrouped] = useState(false);
  const [table, setTable] = useState<'classes' | 'confusion'>('classes');
  const { number, score, ratio } = useFormat();
  const platform = 'excluded_without_confirmed_customer_first' in baseline ? baseline : undefined;
  const license = 'grouped_comparison' in baseline ? baseline : undefined;
  const metrics = grouped ? license?.grouped_comparison : license?.metrics;
  const snapshot = platform?.metrics[stage];
  const matrix = platform?.confusion[stage] ?? (grouped ? metrics?.confusion : license?.confusion);
  const rows = snapshot?.full_per_class ?? metrics?.per_class;
  const values = metrics
    ? [
        [t('modelEval.macro'), score(metrics.macro_f1)],
        [t('datasets.result.correct_dispatch'), number(metrics.correct_dispatch)],
        [t('datasets.result.missed'), number(metrics.missed)],
        [t('modelEval.wrong'), number(metrics.wrong_class)],
        [t('modelEval.falseDispatch'), number(metrics.false_dispatch)],
      ]
    : snapshot && platform
      ? [
          [t('modelEval.businessCoverage'), ratio(snapshot.business_coverage)],
          [t('modelEval.business'), number(platform.metrics.business)],
          [t('modelEval.automatic'), number(snapshot.automatic)],
          [t('modelEval.correct'), number(snapshot.correct)],
        ]
      : [];
  return (
    <section className={ui.stack}>
      <div className={styles.header}>
        <h2>{t('comparison.historical', { folds: baseline.folds })}</h2>
        {platform ? (
          <StagePicker stage={stage} onChange={setStage} />
        ) : (
          <Segmented
            aria-label={t('comparison.method')}
            value={grouped ? 'grouped' : 'stratified'}
            onChange={(value) => setGrouped(value === 'grouped')}
            options={[
              { value: 'stratified', label: t('comparison.stratified') },
              { value: 'grouped', label: t('comparison.grouped') },
            ]}
          />
        )}
      </div>
      <p className={styles.note}>
        {t('comparison.sample', { amount: number(baseline.metrics.count) })} ·{' '}
        {t(
          platform
            ? 'comparison.grouped_customer_first'
            : grouped
              ? 'comparison.grouped'
              : 'comparison.stratified',
        )}
        {platform &&
          ' · ' +
            t('comparison.noFirst', {
              amount: number(platform.excluded_without_confirmed_customer_first),
            })}
        {' · '}
        <Digest value={baseline.model_sha256} />
      </p>
      <dl className={styles.metrics} data-line={line}>
        {values.map(([name, value]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <div className={styles.header}>
        <Segmented<'classes' | 'confusion'>
          value={table}
          onChange={setTable}
          options={[
            { value: 'classes', label: t('comparison.classes') },
            { value: 'confusion', label: t('comparison.confusion') },
          ]}
        />
        <span className={styles.metadata}>
          {t('comparison.reportHash')} <Digest value={baseline.report_sha256} />
        </span>
      </div>
      {table === 'classes' && rows && (
        <ClassTable line={line} rows={rows} automatic={snapshot?.automatic_per_class} />
      )}
      {table === 'confusion' && matrix && <Confusion line={line} matrix={matrix} />}
      <p className={styles.note}>
        {t(platform ? 'comparison.historyPlatform' : 'modelEval.licenseNote')}{' '}
        {t('comparison.separate')}
      </p>
    </section>
  );
}

function LiveCard({ line, data }: { line: BusinessLine; data: Deployment }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const flow = data.active.workflows[line];
  const model = flow.models[0]!;
  const platform = line === 'platform';
  const match = data.baselines[line];
  const baseline =
    match && flow.models.some((m) => m.provider === 'f94' && m.version === match.model_sha256)
      ? match
      : undefined;
  const bundleFor = (m: WorkflowModel) =>
    m.provider === 'f94'
      ? data.bundles.find((b) => b.business_line === line && b.sha256 === m.version)
      : undefined;
  const bundle = bundleFor(model);
  const { number, ratio, score } = useFormat();
  const name = t(`workflow.${line}`);
  const scheme =
    flow.strategy !== 'single'
      ? t(`workflow.strategyNames.${flow.strategy}`)
      : model.provider === 'f94'
        ? t(platform ? 'workflow.ensemble' : 'workflow.lr')
        : model.provider.toUpperCase();
  const Icon = platform ? Layers3 : KeyRound;
  const metrics = baseline?.metrics;
  return (
    <article className={ui.liveCard} data-line={line}>
      <div className={styles.header}>
        <div className={ui.name}>
          <span>
            <Icon size={17} aria-hidden />
          </span>
          <strong>{name}</strong>
        </div>
        <Button
          type="link"
          size="small"
          onClick={() => setOpen(true)}
          aria-label={t('comparison.open', { name })}
        >
          <span className={ui.detailText}>{t('comparison.details')}</span>{' '}
          <ArrowUpRight size={15} />
        </Button>
      </div>
      <div className={ui.identity}>
        <span>{scheme}</span>
        <Digest value={model.version} />
        {flow.models.length > 1 && <span>+{flow.models.length - 1}</span>}
      </div>
      {baseline && metrics && flow.models.length === 1 ? (
        <dl className={ui.kpis}>
          <div>
            <dt>{t('comparison.folds', { folds: baseline.folds })}</dt>
            <dd>
              {number(metrics.count)} <small>{t('comparison.samples')}</small>
            </dd>
          </div>
          {'latest' in metrics ? (
            <>
              <div>
                <dt>{t('comparison.firstCoverage')}</dt>
                <dd>{ratio(metrics.first.business_coverage)}</dd>
              </div>
              <div>
                <dt>{t('comparison.latestCoverage')}</dt>
                <dd>{ratio(metrics.latest.business_coverage)}</dd>
              </div>
            </>
          ) : (
            <>
              <div>
                <dt>{t('modelEval.macro')}</dt>
                <dd>{score(metrics.macro_f1)}</dd>
              </div>
              <div>
                <dt>{t('datasets.result.correct_dispatch')}</dt>
                <dd>{number(metrics.correct_dispatch)}</dd>
              </div>
            </>
          )}
        </dl>
      ) : flow.models.length > 1 ? (
        <p className={styles.note}>{t('comparison.multiple')}</p>
      ) : (
        <p className={styles.note}>{t('comparison.noHistory')}</p>
      )}
      {flow.models.length === 1 && (
        <div className={ui.source}>
          {bundle ? (
            <Link
              to={trainingUrl({
                business_line: line,
                view: 'exports',
                batch_id: bundle.training_export_id,
              })}
            >
              {t('training.batch', { id: bundle.training_export_id })}
            </Link>
          ) : (
            t('comparison.noSource')
          )}
          <CurrentReport bundle={bundle} line={line} onOpen={() => setOpen(false)} />
        </div>
      )}
      <Drawer
        open={open}
        onClose={() => setOpen(false)}
        title={name + ' · ' + scheme}
        size={940}
        destroyOnHidden
      >
        <div className={ui.drawer}>
          <div className={styles.header}>
            <h2>{t('comparison.live')}</h2>
            <span className={styles.metadata}>
              {t('comparison.config', { id: data.active.id })}
              <Digest value={data.active.content_hash} />
            </span>
          </div>
          {flow.models.map((m, index) => (
            <ModelInfo
              key={index}
              model={m}
              bundle={bundleFor(m)}
              line={line}
              onOpen={() => setOpen(false)}
            />
          ))}
          <Policy line={line} workflow={flow} />
          {baseline ? (
            <HistoricalScores line={line} baseline={baseline} />
          ) : (
            <p className={styles.note}>{t('comparison.noHistory')}</p>
          )}
        </div>
      </Drawer>
    </article>
  );
}

export function LiveModels({ data }: { data: Deployment }) {
  const { t } = useTranslation();
  return (
    <Panel index={0} className={styles.panel}>
      <div className={styles.header}>
        <div className={styles.actions}>
          <h2>{t('comparison.live')}</h2>
          <Tag color="success" icon={<CheckCircle2 size={13} aria-hidden />}>
            {t('comparison.config', { id: data.active.id })}
          </Tag>
        </div>
        <ReleaseActions key={data.candidate?.id} data={data} />
      </div>
      <div className={ui.liveGrid}>
        <LiveCard line="platform" data={data} />
        <LiveCard line="license" data={data} />
      </div>
    </Panel>
  );
}
