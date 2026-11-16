import { App, Button, Input, Segmented, Tooltip } from 'antd';
import dayjs from 'dayjs';
import {
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  FlaskConical,
  History,
  Play,
  RotateCcw,
  Scale,
  Trash2,
} from 'lucide-react';
import type { CSSProperties, ReactNode } from 'react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { BatchJob } from '@/api/batchJobs';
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
import { AdminButton } from '@/components/AdminButton';
import { ListEmpty } from '@/components/ListPanel';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';
import settingsStyles from '@/pages/settings/SettingsPage.module.css';
import { SectionError, SectionHead, SectionLoading } from '@/pages/settings/SettingsParts';
import { useValueLabel } from '@/pages/threads/useValueLabel';

import { BatchJobList } from './BatchJobList';
import type { ScoreKey, Trend } from './improvementState';
import { confusionLabels, parseReason, recallLabels, SCORES, trendOf } from './improvementState';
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
  const { t } = useTranslation();
  const comparison = useComparison();

  if (!comparison.data) {
    return comparison.error ? (
      <SectionError
        error={comparison.error}
        onRetry={() => void comparison.refetch()}
        retrying={comparison.isFetching}
      />
    ) : (
      <SectionLoading cards={3} />
    );
  }

  const data = comparison.data;
  const describe = (job: BatchJob) =>
    job.effective_config_id === data.active.id
      ? t('optimization.evaluation.targets.active')
      : job.effective_config_id === data.candidate?.id
        ? t('optimization.evaluation.targets.candidate')
        : t('optimization.evaluation.targets.other', { id: job.effective_config_id });

  return (
    <>
      <Panel index={0} className={settingsStyles.card} aria-labelledby="optimization-evaluate">
        <SectionHead
          id="optimization-evaluate"
          title={t('optimization.evaluation.title')}
          hint={t('optimization.evaluation.hint')}
        />
        <div className={styles.runCards}>
          <RunCard target="active" config={data.active} />
          <RunCard target="candidate" config={data.candidate} />
        </div>
        <h3 className={styles.areaTitle}>{t('optimization.jobs.title')}</h3>
        <BatchJobList kind="eval" describe={describe} />
      </Panel>
      <ComparisonPanel data={data} />
      <ConfusionPanel data={data} />
      <HistoryPanel />
    </>
  );
}

function RunCard({ target, config }: { target: EvalTarget; config: ConfigRef | null }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const format = useFormat();
  const estimate = useEvaluationEstimate(target, config !== null);
  const start = useStartEvaluation();
  const plan = estimate.data;
  const blocked = !config || !plan || !plan.allowed || plan.conversations === 0;

  return (
    <section className={styles.runCard} aria-label={t(`optimization.evaluation.targets.${target}`)}>
      <div className={styles.runHead}>
        <strong>{t(`optimization.evaluation.targets.${target}`)}</strong>
        {config && <ConfigName config={config} />}
      </div>
      <p className={styles.quiet}>
        {!config
          ? t('optimization.evaluation.noCandidate')
          : !plan
            ? t('optimization.loading')
            : plan.conversations === 0
              ? t('optimization.evaluation.noCases')
              : !plan.allowed
                ? t(
                    `optimization.jobs.refused.${plan.reason === 'budget' ? 'budget' : 'batch_size'}`,
                    {
                      count: plan.conversations,
                      tokens: format.number(plan.tokens),
                    },
                  )
                : t('optimization.evaluation.estimate', {
                    count: plan.conversations,
                    tokens: format.number(plan.tokens),
                  })}
      </p>
      <AdminButton
        icon={<Play size={14} />}
        disabled={blocked}
        loading={start.isPending}
        onClick={() =>
          start.mutateAsync(target).then(
            () => void message.success(t('optimization.evaluation.started')),
            () => undefined,
          )
        }
      >
        {t('optimization.evaluation.run')}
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

function ComparisonPanel({ data }: { data: Comparison }) {
  const { t } = useTranslation();
  const format = useFormat();
  const { modal } = App.useApp();
  const admin = useIsAdmin();
  const label = useValueLabel();
  const discard = useDiscardCandidate();
  const restored = useRestoredNotice();
  const { baseline, proposed, candidate, gate } = data;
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

  if (!candidate) {
    return (
      <Panel index={1} className={settingsStyles.card} aria-labelledby="optimization-comparison">
        {head}
        <ListEmpty
          icon={Scale}
          title={t('optimization.evaluation.noCandidate')}
          hint={t('optimization.evaluation.noCandidateHint')}
        />
      </Panel>
    );
  }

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
                <th scope="row">{t(`optimization.evaluation.scores.${key}`)}</th>
                <td>{value(key, baseline)}</td>
                <td>{value(key, proposed)}</td>
                <td>
                  <TrendMark trend={trendOf(baseline?.[key], proposed?.[key], lowerIsBetter)} />
                </td>
              </tr>
            ))}
            <tr>
              <th scope="row">{t('optimization.evaluation.scores.cases')}</th>
              <td>{baseline ? format.number(baseline.case_count) : '—'}</td>
              <td>{proposed ? format.number(proposed.case_count) : '—'}</td>
              <td />
            </tr>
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
        <GateBlock data={data} baseline={baseline} proposed={proposed} />
      )}
    </Panel>
  );
}

function GateBlock({
  data,
  baseline,
  proposed,
}: {
  data: Comparison;
  baseline: EvalRun;
  proposed: EvalRun;
}) {
  const { t } = useTranslation();
  const { message } = App.useApp();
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
              onClick={() => void activateNow()}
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

function ConfusionPanel({ data }: { data: Comparison }) {
  const { t } = useTranslation();
  const label = useValueLabel();
  const format = useFormat();
  const runs = { candidate: data.proposed, active: data.baseline };
  const [chosen, setChosen] = useState<EvalTarget>(data.proposed ? 'candidate' : 'active');
  const run = runs[chosen] ?? data.proposed ?? data.baseline;

  return (
    <Panel index={2} className={settingsStyles.card} aria-labelledby="optimization-confusion">
      <SectionHead
        id="optimization-confusion"
        title={t('optimization.evaluation.confusion.title')}
        hint={t('optimization.evaluation.confusion.hint')}
        extra={
          data.proposed &&
          data.baseline && (
            <Segmented<EvalTarget>
              size="small"
              value={chosen}
              onChange={setChosen}
              aria-label={t('optimization.evaluation.confusion.run')}
              options={(['candidate', 'active'] as const).map((value) => ({
                value,
                label: t(`optimization.evaluation.targets.${value}`),
              }))}
            />
          )
        }
      />
      {!run ? (
        <p className={styles.quiet}>{t('optimization.evaluation.confusion.none')}</p>
      ) : (
        <ConfusionMatrix
          run={run}
          label={(code) => label('category', code)}
          number={format.number}
        />
      )}
    </Panel>
  );
}

function ConfusionMatrix({
  run,
  label,
  number,
}: {
  run: EvalRun;
  label: (code: string) => string;
  number: (value: number) => string;
}) {
  const { t } = useTranslation();
  const labels = confusionLabels(run);
  if (labels.length === 0) {
    return <p className={styles.quiet}>{t('optimization.evaluation.confusion.none')}</p>;
  }
  return (
    <div className={styles.tableScroll}>
      <table className={styles.matrix}>
        <caption className={styles.visuallyHidden}>
          {t('optimization.evaluation.confusion.caption')}
        </caption>
        <thead>
          <tr>
            <th scope="col" className={styles.matrixCorner}>
              <span>{t('optimization.evaluation.confusion.expected')}</span>
              <span>{t('optimization.evaluation.confusion.predicted')}</span>
            </th>
            {labels.map((code) => (
              <th key={code} scope="col">
                {label(code)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {labels.map((expected) => {
            const row = run.confusion[expected] ?? {};
            const total = Object.values(row).reduce((sum, count) => sum + count, 0);
            return (
              <tr key={expected}>
                <th scope="row">{label(expected)}</th>
                {labels.map((predicted) => {
                  const count = row[predicted] ?? 0;
                  return (
                    <td
                      key={predicted}
                      data-correct={expected === predicted || undefined}
                      data-empty={count === 0 || undefined}
                      style={{ '--weight': total ? count / total : 0 } as CSSProperties}
                    >
                      {number(count)}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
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
              <ListEmpty
                icon={History}
                title={t('optimization.evaluation.history.empty')}
                hint={t('optimization.evaluation.history.emptyHint')}
              />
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
        <strong>{t(`optimization.evaluation.history.actions.${entry.action}`)}</strong>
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
        {entry.actor_id === me?.id
          ? t('annotations.by.you')
          : t('annotations.by.admin', { id: entry.actor_id })}
        {' · '}
        {dayjs(entry.created_at).format(t('threads.formats.dateTime'))}
      </span>
    </li>
  );
}
