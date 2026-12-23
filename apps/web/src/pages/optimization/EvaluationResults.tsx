import { Segmented } from 'antd';
import dayjs from 'dayjs';
import { Info, KeyRound, Layers3 } from 'lucide-react';
import type { CSSProperties } from 'react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { BusinessLine } from '@/api/annotations';
import type { Comparison, EvalRun, EvalTarget, LicenseReport } from '@/api/evaluations';
import { LICENSE_INTENTS } from '@/api/threads';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';
import { useDisplay } from '@/pages/datasets/datasetState';
import settingsStyles from '@/pages/settings/SettingsPage.module.css';
import { SectionHead } from '@/pages/settings/SettingsParts';
import { useValueLabel } from '@/pages/threads/useValueLabel';

import { confusionLabels } from './improvementState';
import styles from './OptimizationPage.module.css';

type Scores = Pick<EvalRun, 'confusion' | 'macro_f1'>;

function LineSummary({
  line,
  report,
  count,
  selected,
  onSelect,
  controls,
}: {
  line: BusinessLine;
  report: Scores | null;
  count: number;
  selected: boolean;
  onSelect: () => void;
  controls: string;
}) {
  const { t, i18n } = useTranslation();
  const { number, ratio } = useFormat();
  const Icon = line === 'platform' ? Layers3 : KeyRound;
  const correct = Object.entries(report?.confusion ?? {}).reduce(
    (sum, [code, row]) => sum + (row[code] ?? 0),
    0,
  );
  return (
    <button
      type="button"
      className={styles.lineSummary}
      onClick={onSelect}
      aria-pressed={selected}
      aria-controls={controls}
      disabled={!report || !count}
    >
      <span className={styles.lineName}>
        <strong>
          <Icon size={16} aria-hidden />
          {t(`datasets.${line}`)}
        </strong>
        {!!count && (
          <span>
            {t('optimization.evaluation.confusion.sample', { count, total: number(count) })}
          </span>
        )}
      </span>
      {report && count > 0 ? (
        <>
          <span>
            {t('optimization.evaluation.confusion.accuracy')}
            <strong>{ratio(correct / count)}</strong>
          </span>
          <span>
            {t('optimization.evaluation.scores.macro_f1')}
            <strong>
              {report.macro_f1 == null
                ? '—'
                : report.macro_f1.toLocaleString(i18n.language, {
                    minimumFractionDigits: 4,
                    maximumFractionDigits: 4,
                  })}
            </strong>
          </span>
        </>
      ) : (
        <span className={styles.missingReport}>
          {t(
            line === 'license'
              ? 'optimization.evaluation.confusion.noLicense'
              : 'optimization.evaluation.noCases',
          )}
        </span>
      )}
    </button>
  );
}

function LicenseBreakdown({ report }: { report: LicenseReport }) {
  const { t } = useTranslation();
  const { number } = useFormat();
  return (
    <div className={styles.licenseBreakdown}>
      <ul>
        {(['license', 'correct_dispatch', 'missed', 'wrong_class', 'false_dispatch'] as const).map(
          (key) => (
            <li key={key}>
              {t(`optimization.evaluation.confusion.details.${key}`)}
              <strong>{number(report[key])}</strong>
            </li>
          ),
        )}
      </ul>
      <p className={styles.quiet}>
        {t(
          report.license
            ? 'optimization.evaluation.confusion.licenseHint'
            : 'optimization.evaluation.confusion.negatives',
        )}
        {report.supplemented &&
          ' ' +
            t('optimization.evaluation.confusion.supplement', {
              date: dayjs(report.created_at).format(t('threads.formats.dateTime')),
              shared: number(report.shared_count),
              extra: number(report.count - report.shared_count),
            })}
      </p>
    </div>
  );
}

export function EvaluationResults({ data }: { data: Comparison }) {
  const { t, i18n } = useTranslation();
  const label = useValueLabel();
  const license = useDisplay('license');
  const format = useFormat();
  const id = useId();
  const [chosen, setChosen] = useState<EvalTarget>(data.proposed ? 'candidate' : 'active');
  const [line, setLine] = useState<BusinessLine>('platform');
  const runs = { candidate: data.proposed, active: data.baseline };
  const run = runs[chosen] ?? data.proposed ?? data.baseline;
  if (!run) return null;
  const target = run === data.baseline ? 'active' : 'candidate';
  const secondary = run.license_report;
  const reference = data.license_reference;
  const history =
    secondary && run.effective_config_id && reference?.config_ids.includes(run.effective_config_id)
      ? reference
      : null;
  const showLicense = !!secondary && (line === 'license' || run.case_count === 0);
  return (
    <Panel index={2} className={settingsStyles.card} aria-labelledby={id}>
      <SectionHead
        id={id}
        title={t('optimization.evaluation.confusion.results')}
        hint={t('optimization.evaluation.confusion.resultHint', {
          target: t(`optimization.evaluation.targets.${target}`),
          date: dayjs(run.created_at).format(t('threads.formats.dateTime')),
        })}
        extra={
          data.proposed &&
          data.baseline && (
            <Segmented<EvalTarget>
              size="small"
              value={target}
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
      <div className={styles.lineSummaries} role="group" aria-label={t('datasets.line')}>
        <LineSummary
          line="platform"
          report={run}
          count={run.case_count}
          selected={!showLicense}
          onSelect={() => setLine('platform')}
          controls={id + '-matrix'}
        />
        <LineSummary
          line="license"
          report={secondary}
          count={secondary?.count ?? 0}
          selected={showLicense}
          onSelect={() => setLine('license')}
          controls={id + '-matrix'}
        />
      </div>
      <p className={styles.replayNote}>
        <Info aria-hidden size={15} />
        <span>
          {history && secondary
            ? t('optimization.evaluation.confusion.historical', {
                current: format.number(secondary.count),
                original: format.number(history.count),
                folds: history.folds,
                score: history.macro_f1.toLocaleString(i18n.language, {
                  minimumFractionDigits: 4,
                  maximumFractionDigits: 4,
                }),
              })
            : t('optimization.evaluation.confusion.replay')}
        </span>
      </p>
      <div id={id + '-matrix'}>
        {showLicense && <LicenseBreakdown report={secondary} />}
        <div className={styles.matrixHeading}>
          <h3 className={styles.areaTitle}>{t('optimization.evaluation.confusion.title')}</h3>
          <span className={styles.quiet}>{t('optimization.evaluation.confusion.hint')}</span>
        </div>
        <ConfusionMatrix
          run={showLicense ? secondary : run}
          line={showLicense ? 'license' : 'platform'}
          label={showLicense ? license.category : (code) => label('category', code)}
          number={format.number}
        />
      </div>
    </Panel>
  );
}

function ConfusionMatrix({
  run,
  line,
  label,
  number,
}: {
  run: Pick<EvalRun, 'confusion'>;
  line: BusinessLine;
  label: (code: string) => string;
  number: (value: number) => string;
}) {
  const { t } = useTranslation();
  const labels = line === 'license' ? LICENSE_INTENTS : confusionLabels(run);
  if (labels.length === 0) {
    return <p className={styles.quiet}>{t('optimization.evaluation.confusion.none')}</p>;
  }
  return (
    <div className={styles.tableScroll}>
      <table className={styles.matrix}>
        <caption className={styles.visuallyHidden}>
          {t(
            line === 'license'
              ? 'optimization.evaluation.confusion.licenseCaption'
              : 'optimization.evaluation.confusion.caption',
          )}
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
