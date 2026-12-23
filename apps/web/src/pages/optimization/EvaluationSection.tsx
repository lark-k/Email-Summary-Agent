import { App, Button, Input, Tooltip } from 'antd';
import dayjs from 'dayjs';
import {
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  FlaskConical,
  Play,
  RotateCcw,
  Trash2,
} from 'lucide-react';
import type { ReactNode } from 'react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { BatchJob } from '@/api/batchJobs';
import { useBatchJobs } from '@/api/batchJobs';
import type { AuditEntry, ConfigRef, RestoreResult } from '@/api/configs';
import {
  useActivateCandidate,
  useConfigHistory,
  useDiscardCandidate,
  useRollbackConfig,
} from '@/api/configs';
import type { Comparison, EvalRun, EvalTarget } from '@/api/evaluations';
import { useComparison, useEvaluationEstimate, useStartEvaluation } from '@/api/evaluations';
import { useIsAdmin, useMe } from '@/api/session';
import { describeError } from '@/app/errorMessage';
import { AdminButton } from '@/components/AdminButton';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';
import settingsStyles from '@/pages/settings/SettingsPage.module.css';
import { SectionError, SectionHead, SectionLoading } from '@/pages/settings/SettingsParts';
import { useValueLabel } from '@/pages/threads/useValueLabel';

import { BatchJobList } from './BatchJobList';
import { EvaluationResults } from './EvaluationResults';
import type { ScoreKey, Trend } from './improvementState';
import { parseReason, recallLabels, SCORES, trendOf } from './improvementState';
import styles from './OptimizationPage.module.css';
import { isConfigArea } from './optimizationState';

const HASH_PREVIEW = 8;
const MAX_SIGNATURE = 500;
const HISTORY_PREVIEW = 4;

function ConfigName({ config }: { config: ConfigRef }) {
  return (
    <Tooltip title={config.content_hash}>
      <code className={styles.configName}>
        #{config.id} · {config.content_hash.slice(0, HASH_PREVIEW)}
      </code>
    </Tooltip>
  );
}

/** Held-out evaluation of both configurations, the release gate, activation and rollback. */
export function EvaluationSection() {
  const comparison = useComparison();
  if (comparison.error)
    return (
      <SectionError
        error={comparison.error}
        onRetry={() => void comparison.refetch()}
        retrying={comparison.isFetching}
      />
    );
  if (!comparison.data) return <SectionLoading cards={2} />;
  const data = comparison.data;
  return (
    <>
      <EvaluationRuns data={data} refreshing={comparison.isFetching} />
      <HistoryPanel />
    </>
  );
}

/** Reuse the release gate in the model drawer, scoped to the exact pair under review. */
export function ModelGate({ active, candidate }: { active: number; candidate: number }) {
  const { t } = useTranslation();
  const comparison = useComparison();
  const data = comparison.data;
  if (comparison.error)
    return (
      <SectionError
        error={comparison.error}
        onRetry={() => void comparison.refetch()}
        retrying={comparison.isFetching}
      />
    );
  if (!data) return <SectionLoading cards={1} />;
  if (data.active.id !== active || data.candidate?.id !== candidate)
    return <p className={styles.notice}>{t('errors.details.deployment_changed')}</p>;
  return <EvaluationRuns data={data} refreshing={comparison.isFetching} embedded />;
}

function EvaluationRuns({
  data,
  refreshing,
  embedded = false,
}: {
  data: Comparison;
  refreshing: boolean;
  embedded?: boolean;
}) {
  const { t } = useTranslation();
  const jobs = useBatchJobs('eval');
  const { active, candidate } = data;
  const running = (id: number) =>
    !!jobs.data?.items.some((job) => job.effective_config_id === id && job.status === 'running');
  const targetLabel = (job: BatchJob) =>
    job.effective_config_id === active.id
      ? t('optimization.evaluation.targets.active')
      : job.effective_config_id === candidate?.id
        ? t('optimization.evaluation.targets.candidate')
        : t('optimization.evaluation.targets.other', { id: job.effective_config_id });
  const describe = (job: BatchJob) => {
    const report = [data.baseline, data.proposed].find(
      (run) => run?.id === job.eval_run_id,
    )?.license_report;
    if (!report?.supplemented) return targetLabel(job);
    return t('optimization.evaluation.supplemented', {
      target: targetLabel(job),
      extra: report.count - report.shared_count,
    });
  };
  const runs = (
    <>
      <div className={styles.runCards} data-single={!candidate || undefined}>
        <RunCard target="active" config={active} running={running(active.id)} />
        {candidate ? (
          <RunCard target="candidate" config={candidate} running={running(candidate.id)} />
        ) : (
          <section
            className={styles.noCandidate}
            aria-label={t('optimization.evaluation.targets.candidate')}
          >
            <span className={styles.jobStatus}>{t('optimization.evaluation.noCandidate')}</span>
            <p className={styles.quiet}>{t('optimization.evaluation.noCandidateHint')}</p>
          </section>
        )}
      </div>
      {!embedded && <h3 className={styles.areaTitle}>{t('optimization.jobs.title')}</h3>}
      <BatchJobList kind="eval" items={jobs.data?.items} describe={describe} />
    </>
  );
  return (
    <>
      {embedded ? (
        runs
      ) : (
        <Panel index={0} className={settingsStyles.card} aria-labelledby="optimization-evaluate">
          <SectionHead
            id="optimization-evaluate"
            title={t('optimization.evaluation.title')}
            hint={t('optimization.evaluation.hint')}
          />
          {runs}
        </Panel>
      )}
      {candidate &&
        !running(active.id) &&
        !running(candidate.id) &&
        !refreshing &&
        jobs.isSuccess && <ComparisonPanel data={data} confirmActivation={embedded} />}
      {(data.baseline || data.proposed) && <EvaluationResults data={data} />}
    </>
  );
}

function RunCard({
  target,
  config,
  running,
}: {
  target: EvalTarget;
  config: ConfigRef;
  running: boolean;
}) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const format = useFormat();
  const estimate = useEvaluationEstimate(target, config.id);
  const start = useStartEvaluation(config.id);
  const plan = estimate.data;
  const blocked = running || estimate.isError || !plan?.allowed || plan.conversations === 0;
  const refused = (reason: string | null, count: number, tokens: number) =>
    t(`optimization.jobs.refused.${reason === 'budget' ? 'budget' : 'batch_size'}`, {
      count,
      tokens: format.number(tokens),
    });
  const run = () =>
    start.mutate(target, {
      onSuccess: (job) => {
        if (job.status === 'rejected') {
          void message.warning(refused(job.reason, job.estimated_count, job.estimated_tokens));
        } else {
          void message.success(t('optimization.evaluation.started'));
        }
      },
    });
  const size = plan?.batch_size ?? 0;
  const count = plan?.conversations ?? 0;

  return (
    <section className={styles.runCard} aria-label={t(`optimization.evaluation.targets.${target}`)}>
      <div className={styles.runHead}>
        <strong>{t(`optimization.evaluation.targets.${target}`)}</strong>
        <ConfigName config={config} />
      </div>
      {estimate.isError ? (
        <p className={styles.jobReason}>
          {describeError(estimate.error, t)}
          <Button
            type="link"
            size="small"
            loading={estimate.isFetching}
            onClick={() => void estimate.refetch()}
          >
            {t('list.retry')}
          </Button>
        </p>
      ) : (
        <>
          <p className={plan && !plan.allowed ? styles.jobReason : styles.quiet}>
            {!plan
              ? t('optimization.loading')
              : count === 0
                ? t('optimization.evaluation.noCases')
                : !plan.allowed
                  ? refused(plan.reason, count, plan.tokens)
                  : plan.uses_token_budget
                    ? t('optimization.evaluation.estimate', {
                        count,
                        tokens: format.number(plan.tokens),
                      })
                    : t(
                        plan.platform_cases === 0
                          ? 'optimization.evaluation.localOnly'
                          : 'optimization.evaluation.simulated',
                        { count },
                      )}
          </p>
          {plan && count > 0 && plan.platform_cases !== undefined && (
            <p className={styles.quiet} data-coverage>
              {t(
                plan.platform_cases + plan.license_cases > count
                  ? 'optimization.evaluation.coverage'
                  : 'optimization.evaluation.separateCoverage',
                {
                  platform: format.number(plan.platform_cases),
                  license: format.number(plan.license_cases),
                },
              )}
            </p>
          )}
          {size > 0 && count > size && plan?.reason !== 'batch_size' && (
            <p className={styles.batchPlan}>
              {t('optimization.evaluation.batches', { batches: Math.ceil(count / size), size })}
              {count % size > 0 && t('optimization.evaluation.lastBatch', { last: count % size })}
            </p>
          )}
        </>
      )}
      <AdminButton
        type={target === 'active' ? 'primary' : 'default'}
        icon={<Play size={14} />}
        disabled={blocked}
        loading={start.isPending}
        onClick={run}
      >
        {t(running ? 'optimization.jobs.statuses.running' : 'optimization.evaluation.run')}
      </AdminButton>
    </section>
  );
}

function TrendMark({ trend }: { trend: Trend }) {
  const { t } = useTranslation();
  if (trend === null) return null;
  const Icon = trend === 'better' ? ArrowUpRight : trend === 'worse' ? ArrowDownRight : ArrowRight;
  return (
    <span className={styles.trend} data-trend={trend}>
      <Icon size={13} aria-hidden="true" />
      {t(`optimization.evaluation.trends.${trend}`)}
    </span>
  );
}

function ComparisonPanel({
  data,
  confirmActivation,
}: {
  data: Comparison;
  confirmActivation?: boolean;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const { modal } = App.useApp();
  const admin = useIsAdmin();
  const label = useValueLabel();
  const discard = useDiscardCandidate();
  const restored = useRestoredNotice();
  const { baseline, proposed, candidate, gate } = data;
  const currentLicense = baseline?.license_report;
  const nextLicense = proposed?.license_report;
  const sameLicenseCases = currentLicense?.dataset_version === nextLicense?.dataset_version;
  const licenseScore = (report: EvalRun['license_report'] | undefined) =>
    report?.macro_f1 == null ? '—' : format.score(report.macro_f1);
  const value = (key: ScoreKey, run: EvalRun | null) => {
    const score = run?.[key];
    if (score === null || score === undefined) return t('optimization.evaluation.unknown');
    return key === 'macro_f1' ? format.score(score) : format.ratio(score);
  };

  const discardNow = () =>
    modal.confirm({
      title: t('optimization.evaluation.discard.title'),
      content: t('optimization.evaluation.discard.content'),
      okText: t('optimization.evaluation.discard.ok'),
      okButtonProps: { danger: true },
      cancelText: t('list.cancel'),
      onOk: () =>
        discard.mutateAsync().then(
          (result) => restored(result, t('optimization.evaluation.discard.done')),
          () => undefined,
        ),
    });

  const head = (
    <SectionHead
      id="optimization-comparison"
      title={t('optimization.evaluation.comparison')}
      hint={t('optimization.evaluation.comparisonHint')}
      extra={
        candidate &&
        admin && (
          <Button danger icon={<Trash2 size={14} />} onClick={discardNow}>
            {t('optimization.evaluation.discard.button')}
          </Button>
        )
      }
    />
  );

  if (!candidate) return null;
  const categories = recallLabels(baseline, proposed);
  return (
    <Panel index={1} className={settingsStyles.card} aria-labelledby="optimization-comparison">
      {head}
      {(!baseline || !proposed) && (
        <p className={styles.notice} role="status">
          {t(
            !baseline && !proposed
              ? 'optimization.evaluation.missing.both'
              : !baseline
                ? 'optimization.evaluation.missing.active'
                : 'optimization.evaluation.missing.candidate',
          )}
        </p>
      )}
      <div className={styles.tableScroll}>
        <table className={styles.scores}>
          <thead>
            <tr>
              <th scope="col">{t('optimization.evaluation.columns.measure')}</th>
              <th scope="col">{t('optimization.evaluation.targets.active')}</th>
              <th scope="col">{t('optimization.evaluation.targets.candidate')}</th>
              <th scope="col">{t('optimization.evaluation.columns.change')}</th>
            </tr>
          </thead>
          <tbody>
            {SCORES.map(({ key, lowerIsBetter }) => (
              <tr key={key}>
                <th scope="row">
                  {key === 'macro_f1' && (currentLicense || nextLicense)
                    ? t('optimization.evaluation.scores.platformF1')
                    : t(`optimization.evaluation.scores.${key}`)}
                </th>
                <td>{value(key, baseline)}</td>
                <td>{value(key, proposed)}</td>
                <td>
                  <TrendMark trend={trendOf(baseline?.[key], proposed?.[key], lowerIsBetter)} />
                </td>
              </tr>
            ))}
            <tr>
              <th scope="row">
                {t(
                  currentLicense || nextLicense
                    ? 'optimization.evaluation.scores.platformCases'
                    : 'optimization.evaluation.scores.cases',
                )}
              </th>
              <td>{baseline ? format.number(baseline.case_count) : '—'}</td>
              <td>{proposed ? format.number(proposed.case_count) : '—'}</td>
              <td />
            </tr>
            {(currentLicense || nextLicense) && (
              <>
                <tr>
                  <th scope="row">{t('optimization.evaluation.scores.licenseF1')}</th>
                  <td>{licenseScore(currentLicense)}</td>
                  <td>{licenseScore(nextLicense)}</td>
                  <td>
                    {currentLicense &&
                      nextLicense &&
                      (sameLicenseCases ? (
                        <TrendMark trend={trendOf(currentLicense.macro_f1, nextLicense.macro_f1)} />
                      ) : (
                        t('optimization.evaluation.scores.different')
                      ))}
                  </td>
                </tr>
                <tr>
                  <th scope="row">{t('optimization.evaluation.scores.licenseCases')}</th>
                  <td>{currentLicense ? format.number(currentLicense.count) : '—'}</td>
                  <td>{nextLicense ? format.number(nextLicense.count) : '—'}</td>
                  <td />
                </tr>
              </>
            )}
            {categories.map((category) => (
              <tr key={category} data-recall>
                <th scope="row">
                  {t('optimization.evaluation.scores.recall', {
                    category: label('category', category),
                  })}
                </th>
                <td>{format.ratio(baseline?.recall[category] ?? 0)}</td>
                <td>{format.ratio(proposed?.recall[category] ?? 0)}</td>
                <td>
                  <TrendMark
                    trend={trendOf(baseline?.recall[category], proposed?.recall[category])}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {gate && baseline && proposed && (
        <GateBlock
          key={baseline.id + '-' + proposed.id}
          data={data}
          baseline={baseline}
          proposed={proposed}
          confirmActivation={confirmActivation}
        />
      )}
    </Panel>
  );
}

function GateBlock({
  data,
  baseline,
  proposed,
  confirmActivation,
}: {
  data: Comparison;
  baseline: EvalRun;
  proposed: EvalRun;
  confirmActivation?: boolean;
}) {
  const { t } = useTranslation();
  const { message, modal } = App.useApp();
  const admin = useIsAdmin();
  const label = useValueLabel();
  const format = useFormat();
  const activate = useActivateCandidate();
  const formId = useId();
  const [signature, setSignature] = useState('');
  const gate = data.gate!;
  const signed = signature.trim();
  const blocked = gate.status === 'fail' || gate.status === 'not_comparable';
  const allowed = gate.status === 'pass' || (gate.status === 'needs_signature' && !!signed);
  const counts = Object.entries(data.case_counts).sort(([a], [b]) => a.localeCompare(b));

  const activateNow = () =>
    activate
      .mutateAsync({
        baseline_run_id: baseline.id,
        candidate_run_id: proposed.id,
        signature: signed || undefined,
      })
      .then(
        () => void message.success(t('optimization.evaluation.gate.activated')),
        () => undefined,
      );

  return (
    <section className={styles.gate} data-status={gate.status} aria-labelledby={`${formId}-gate`}>
      <div className={styles.gateHead}>
        <h3 id={`${formId}-gate`} className={styles.areaTitle}>
          {t('optimization.evaluation.gate.title')}
        </h3>
        <span className={styles.gateStatus} data-status={gate.status}>
          {t(`optimization.evaluation.gate.statuses.${gate.status}`)}
        </span>
      </div>
      <p className={styles.quiet}>{t(`optimization.evaluation.gate.hints.${gate.status}`)}</p>
      {gate.reasons.length > 0 && (
        <ul className={styles.reasons}>
          {gate.reasons.map((code) => {
            const { key, category } = parseReason(code);
            return (
              <li key={code}>
                {key
                  ? t(`optimization.evaluation.reasons.${key}`, {
                      category: category ? label('category', category) : '',
                      min: data.min_cases_per_category,
                    })
                  : code}
              </li>
            );
          })}
        </ul>
      )}
      {counts.length > 0 && (
        <ul className={styles.caseCounts} aria-label={t('optimization.evaluation.gate.cases')}>
          {counts.map(([category, count]) => (
            <li key={category} data-short={count < data.min_cases_per_category || undefined}>
              <span>{label('category', category)}</span>
              <strong>
                {format.number(count)} / {format.number(data.min_cases_per_category)}
              </strong>
            </li>
          ))}
        </ul>
      )}
      {admin ? (
        <div className={styles.activation}>
          {gate.status === 'needs_signature' && (
            <div className={styles.field}>
              <label htmlFor={`${formId}-signature`} className={styles.fieldLabel}>
                {t('optimization.evaluation.gate.signature')}
              </label>
              <Input.TextArea
                id={`${formId}-signature`}
                value={signature}
                onChange={(event) => setSignature(event.target.value)}
                placeholder={t('optimization.evaluation.gate.signaturePlaceholder')}
                maxLength={MAX_SIGNATURE}
                autoSize={{ minRows: 2, maxRows: 4 }}
              />
            </div>
          )}
          <p className={settingsStyles.modalNote}>
            {t(
              blocked
                ? 'optimization.evaluation.gate.blocked'
                : 'optimization.evaluation.gate.effect',
            )}
          </p>
          <div className={styles.dialogFooter}>
            <Button
              type="primary"
              icon={<FlaskConical size={14} />}
              disabled={!allowed}
              loading={activate.isPending}
              onClick={() => {
                if (!confirmActivation) return void activateNow();
                modal.confirm({
                  title: t('comparison.activateTitle', { id: data.candidate?.id }),
                  content: t('comparison.activateBody', {
                    before: data.active.content_hash.slice(0, 12),
                    after: data.candidate?.content_hash.slice(0, 12),
                  }),
                  okText: t('optimization.evaluation.gate.activate'),
                  cancelText: t('list.cancel'),
                  onOk: activateNow,
                });
              }}
            >
              {t('optimization.evaluation.gate.activate')}
            </Button>
          </div>
        </div>
      ) : (
        <p className={settingsStyles.muted}>{t('optimization.evaluation.gate.viewerHint')}</p>
      )}
    </section>
  );
}

/** Confirms a rollback or discard, listing what the working copy could not take back. */
function useRestoredNotice() {
  const { t } = useTranslation();
  const { modal, message } = App.useApp();
  return (result: RestoreResult, done: string) => {
    if (result.unresolved.length === 0) {
      void message.success(done);
      return;
    }
    const names = result.unresolved.map(({ path: [area = '', ...rest] }) =>
      [isConfigArea(area) ? t(`optimization.changes.areas.${area}`) : area, ...rest].join(' › '),
    );
    modal.warning({
      title: done,
      content: (
        <div className={styles.unresolved}>
          <p>{t('optimization.evaluation.unresolved.hint')}</p>
          <ul>
            {[...new Set(names)].map((name) => (
              <li key={name}>
                <code>{name}</code>
              </li>
            ))}
          </ul>
        </div>
      ),
      okText: t('optimization.evaluation.unresolved.ok'),
    });
  };
}

function HistoryPanel() {
  const { t } = useTranslation();
  const { modal } = App.useApp();
  const history = useConfigHistory();
  const rollback = useRollbackConfig();
  const restored = useRestoredNotice();
  const admin = useIsAdmin();
  const [allPrevious, setAllPrevious] = useState(false);
  const [allEntries, setAllEntries] = useState(false);

  const rollbackTo = (config: ConfigRef) =>
    modal.confirm({
      title: t('optimization.evaluation.history.rollbackTitle', { id: config.id }),
      content: t('optimization.evaluation.history.rollbackContent'),
      okText: t('optimization.evaluation.history.rollback'),
      okButtonProps: { danger: true },
      cancelText: t('list.cancel'),
      onOk: () =>
        rollback.mutateAsync(config.id).then(
          (result) => restored(result, t('optimization.evaluation.history.rolledBack')),
          () => undefined,
        ),
    });

  return (
    <Panel index={3} className={settingsStyles.card} aria-labelledby="optimization-history">
      <SectionHead
        id="optimization-history"
        title={t('optimization.evaluation.history.title')}
        hint={t('optimization.evaluation.history.hint')}
      />
      {!history.data ? (
        <p className={styles.quiet}>{t('optimization.loading')}</p>
      ) : (
        <div className={styles.historyColumns}>
          <section aria-label={t('optimization.evaluation.history.previous')}>
            <h3 className={styles.areaTitle}>{t('optimization.evaluation.history.previous')}</h3>
            {history.data.previous.length === 0 ? (
              <p className={styles.quiet}>{t('optimization.evaluation.history.noPrevious')}</p>
            ) : (
              <HistoryScroll expanded={allPrevious} newest={history.data.previous[0]?.id}>
                <ul className={styles.previous}>
                  {shown(history.data.previous, allPrevious).map((config) => (
                    <li key={config.id}>
                      <span className={settingsStyles.stack}>
                        <ConfigName config={config} />
                        <span className={settingsStyles.muted}>
                          {dayjs(config.created_at).format(t('threads.formats.dateTime'))}
                        </span>
                      </span>
                      {admin && (
                        <Button
                          size="small"
                          icon={<RotateCcw size={13} />}
                          onClick={() => rollbackTo(config)}
                        >
                          {t('optimization.evaluation.history.rollback')}
                        </Button>
                      )}
                    </li>
                  ))}
                </ul>
              </HistoryScroll>
            )}
            <MoreToggle
              total={history.data.previous.length}
              expanded={allPrevious}
              onToggle={() => setAllPrevious((value) => !value)}
            />
          </section>
          <section aria-label={t('optimization.evaluation.history.log')}>
            <h3 className={styles.areaTitle}>{t('optimization.evaluation.history.log')}</h3>
            {history.data.entries.length === 0 ? (
              <p className={styles.quiet}>{t('optimization.evaluation.history.empty')}</p>
            ) : (
              <HistoryScroll expanded={allEntries} newest={history.data.entries[0]?.id}>
                <ol className={styles.audit}>
                  {shown(history.data.entries, allEntries).map((entry) => (
                    <AuditRow key={entry.id} entry={entry} />
                  ))}
                </ol>
              </HistoryScroll>
            )}
            <MoreToggle
              total={history.data.entries.length}
              expanded={allEntries}
              onToggle={() => setAllEntries((value) => !value)}
            />
          </section>
        </div>
      )}
    </Panel>
  );
}

/**
 * An expanded history list scrolls inside a box of its own instead of stretching the card.
 * It remounts when a newer item arrives: Chromium can leave a reused scroller blank after the
 * list changes while the panels above resize.
 */
function HistoryScroll({
  expanded,
  newest,
  children,
}: {
  expanded: boolean;
  newest: number | undefined;
  children: ReactNode;
}) {
  if (!expanded) return children;
  return (
    <div key={newest} className={styles.historyScroll} tabIndex={0}>
      {children}
    </div>
  );
}

/** The newest items of a history list, or all of them once expanded. */
const shown = <T,>(items: T[], expanded: boolean) =>
  expanded ? items : items.slice(0, HISTORY_PREVIEW);

function MoreToggle({
  total,
  expanded,
  onToggle,
}: {
  total: number;
  expanded: boolean;
  onToggle: () => void;
}) {
  const { t } = useTranslation();
  if (total <= HISTORY_PREVIEW) return null;
  return (
    <Button
      type="link"
      size="small"
      className={styles.moreToggle}
      aria-expanded={expanded}
      onClick={onToggle}
    >
      {expanded
        ? t('optimization.evaluation.history.showFewer')
        : t('optimization.evaluation.history.showAll', { count: total })}
    </Button>
  );
}

function AuditRow({ entry }: { entry: AuditEntry }) {
  const { t } = useTranslation();
  const me = useMe().data;
  return (
    <li className={styles.auditRow} data-action={entry.action}>
      <div className={styles.auditHead}>
        <strong>
          {entry.reasons.includes('real_summaries')
            ? t('optimization.evaluation.history.enabledSummaries')
            : t(`optimization.evaluation.history.actions.${entry.action}`)}
        </strong>
        {entry.gate_status && (
          <span className={styles.gateStatus} data-status={entry.gate_status}>
            {t(`optimization.evaluation.gate.statuses.${entry.gate_status}`)}
          </span>
        )}
      </div>
      <div className={styles.auditConfigs}>
        {entry.source && <ConfigName config={entry.source} />}
        {entry.source && entry.target && (
          <ArrowRight size={12} aria-hidden="true" className={styles.arrow} />
        )}
        {entry.target && <ConfigName config={entry.target} />}
      </div>
      {entry.signature && <p className={styles.signature}>“{entry.signature}”</p>}
      <span className={settingsStyles.muted}>
        {entry.actor_id === null
          ? t('optimization.evaluation.history.system')
          : entry.actor_id === me?.id
            ? t('annotations.by.you')
            : t('annotations.by.admin', { id: entry.actor_id })}
        {' · '}
        {dayjs(entry.created_at).format(t('threads.formats.dateTime'))}
      </span>
    </li>
  );
}
