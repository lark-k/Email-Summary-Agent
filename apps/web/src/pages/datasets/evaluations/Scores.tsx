import { Segmented, Spin } from 'antd';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';

import type { BusinessLine } from '@/api/annotations';
import { useDatasetSummary } from '@/api/datasets';
import type { CaseFilter, Mode, Stage } from '@/api/modelComparison';
import type { EvaluationDetail, LicenseReport, PlatformReport } from '@/api/modelEvaluations';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';

import { datasetUrl, useDisplay } from '../datasetState';
import { LoadError } from '../shared';
import { JointScores } from './JointScores';
import { VersionComparison } from './VersionComparison';
import { type ReportView, type Drill, views, caseUrl } from './reportState';
import { ClassTable, Confusion, StagePicker } from './ScoreTables';
import ui from './Reports.module.css';
import styles from './Evaluations.module.css';

export function EvaluationCoverage({ line }: { line: BusinessLine }) {
  const { t } = useTranslation();
  const summary = useDatasetSummary(line);
  const { category, format, percent } = useDisplay(line, summary.data?.categories);
  if (summary.error) return <LoadError error={summary.error} retry={summary.refetch} />;
  if (!summary.data) return <Spin />;
  const rows = summary.data.categories.filter((row) => row.eval > 0);
  if (!rows.length) return null;
  return (
    <Panel index={1} className={styles.panel}>
      <div className={styles.header}>
        <h2>{t('modelEval.coverage')}</h2>
        <span className={styles.note}>{t(`datasets.scope.${line}`)}</span>
      </div>
      <table className={styles.table}>
        <thead>
          <tr>
            <th scope="col">{t('datasets.category')}</th>
            <th scope="col">{t('datasets.total')}</th>
            <th scope="col">{t('modelEval.eligible')}</th>
            <th scope="col">{t('modelEval.excluded')}</th>
            <th scope="col">{t('modelEval.availableRate')}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const ratio = row.eval_with_text / row.eval;
            return (
              <tr key={row.category}>
                <th scope="row">
                  <Link
                    to={datasetUrl({
                      business_line: line,
                      dataset: 'eval',
                      category: row.category,
                    })}
                  >
                    {category(row.category)}
                  </Link>
                </th>
                <td data-label={t('datasets.total')}>{format(row.eval)}</td>
                <td data-label={t('modelEval.eligible')}>{format(row.eval_with_text)}</td>
                <td data-label={t('modelEval.excluded')}>
                  {format(row.eval - row.eval_with_text)}
                </td>
                <td className={styles.rate} data-label={t('modelEval.availableRate')}>
                  <div>
                    <div className={styles.bar}>
                      <span style={{ width: ratio * 100 + '%' }} />
                    </div>
                    {percent(ratio)}
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </Panel>
  );
}

export function Scores({
  run,
  report,
}: {
  run: EvaluationDetail;
  report: PlatformReport | LicenseReport;
}) {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const line = run.bundle.business_line;
  const view = views.find((option) => option === params.get('tab')) ?? 'classes';
  const stage = params.get('stage') === 'first' ? 'first' : 'latest';
  const raw = params.get('mode') === 'raw';
  const { format, percent } = useDisplay(line);
  const { score } = useFormat();
  const snapshot = 'latest' in report ? report[stage] : undefined;
  const update = (tab: ReportView, next: Stage = stage, kind?: Mode) => {
    const query = new URLSearchParams(params);
    if (kind) query.set('mode', kind);
    else if (view !== tab) query.delete('mode');
    query.set('tab', tab);
    query.set('job_id', String(run.id));
    if (snapshot) query.set('stage', next);
    setParams(query, { replace: true, preventScrollReset: true });
  };
  const mode = snapshot && !(raw && view === 'confusion') ? 'full' : 'raw';
  const drill: Drill = (filters) =>
    caseUrl(line, run.id, { stage: snapshot ? stage : 'latest', mode, ...filters }, view);
  const matrix =
    'macro_f1' in report ? report.confusion : raw ? snapshot?.confusion : snapshot?.full_confusion;
  const metrics: [string, string, CaseFilter?][] =
    'macro_f1' in report
      ? [
          [t('modelEval.macro'), score(report.macro_f1)],
          [
            t('datasets.result.correct_dispatch'),
            format(report.correct_dispatch),
            { result: 'correct_dispatch' },
          ],
          [t('datasets.result.missed'), format(report.missed), { result: 'missed' }],
          [t('modelEval.wrong'), format(report.wrong_class), { result: 'wrong_class' }],
          [
            t('modelEval.falseDispatch'),
            format(report.false_dispatch),
            { result: 'false_dispatch' },
          ],
        ]
      : [
          [t('modelEval.businessCoverage'), percent(report[stage].business_coverage)],
          [t('modelEval.business'), format(report.business)],
          [t('modelEval.automatic'), format(report[stage].automatic), { mode: 'automatic' }],
          [
            t('modelEval.correct'),
            format(report[stage].correct),
            { mode: 'automatic', result: 'correct' },
          ],
        ];
  const rows = 'macro_f1' in report ? report.per_class : report[stage].full_per_class;
  return (
    <>
      <div className={styles.header}>
        <h2>{t('modelEval.results')}</h2>
        {snapshot && view !== 'joint' && (
          <StagePicker stage={stage} onChange={(value) => update(view, value)} />
        )}
      </div>
      <nav className={ui.tabs} aria-label={t('modelEval.results')}>
        {views.map((key) => (
          <button key={key} type="button" aria-pressed={view === key} onClick={() => update(key)}>
            {t(`comparison.${key}`)}
          </button>
        ))}
      </nav>
      {view === 'comparison' ? (
        <VersionComparison
          run={run}
          stage={stage}
          kind={params.get('mode') === 'automatic' ? 'automatic' : 'full'}
          onKind={(kind) => update(view, stage, kind)}
        />
      ) : view === 'joint' ? (
        <JointScores run={run} />
      ) : (
        <>
          <dl className={styles.metrics} data-line={line}>
            {metrics.map(([label, value, filters]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>
                  {filters && value !== '0' ? (
                    <Link to={drill(filters)} aria-label={label + ' · ' + value}>
                      {value}
                    </Link>
                  ) : (
                    value
                  )}
                </dd>
              </div>
            ))}
          </dl>
          <div className={styles.header}>
            <p className={styles.note}>
              {t(snapshot ? 'modelEval.platformNote' : 'modelEval.licenseNote')}
            </p>
            <div className={styles.actions}>
              <Link to={drill({})}>
                {t('comparison.allCases', { amount: format(report.count) })}
              </Link>
              <Link to={drill({ result: 'incorrect' })}>{t('comparison.errors')}</Link>
            </div>
          </div>
          {view === 'classes' ? (
            <ClassTable
              line={line}
              rows={rows}
              automatic={snapshot?.automatic_per_class}
              drill={drill}
              drillAuto={(filters) => drill({ ...filters, mode: 'automatic' })}
            />
          ) : (
            <>
              {snapshot && (
                <div className={styles.actions}>
                  <Segmented<'raw' | 'full'>
                    value={raw ? 'raw' : 'full'}
                    onChange={(value) => update(view, stage, value)}
                    options={[
                      { value: 'full', label: t('comparison.full') },
                      { value: 'raw', label: t('comparison.raw') },
                    ]}
                  />
                  <span className={styles.note}>
                    {t(raw ? 'comparison.rawHint' : 'comparison.fullHint')}
                  </span>
                </div>
              )}
              {matrix && <Confusion line={line} matrix={matrix} drill={drill} />}
            </>
          )}
        </>
      )}
    </>
  );
}
