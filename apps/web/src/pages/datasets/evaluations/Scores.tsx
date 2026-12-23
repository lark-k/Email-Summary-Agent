import { Segmented, Spin } from 'antd';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { BusinessLine } from '@/api/annotations';
import { useDatasetSummary } from '@/api/datasets';
import type { LicenseReport, PlatformReport } from '@/api/modelEvaluations';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';

import { datasetUrl, useDisplay } from '../datasetState';
import { LoadError } from '../shared';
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
  line,
  report,
}: {
  line: BusinessLine;
  report: PlatformReport | LicenseReport;
}) {
  const { t } = useTranslation();
  const [stage, setStage] = useState<'first' | 'latest'>('latest');
  const summary = useDatasetSummary(line);
  const { category, format, percent } = useDisplay(line, summary.data?.categories);
  const { score } = useFormat();
  const snapshot = 'latest' in report ? report[stage] : undefined;
  const metrics =
    'macro_f1' in report
      ? [
          [t('modelEval.macro'), score(report.macro_f1)],
          [t('datasets.result.correct_dispatch'), format(report.correct_dispatch)],
          [t('datasets.result.missed'), format(report.missed)],
          [t('modelEval.wrong'), format(report.wrong_class)],
          [t('modelEval.falseDispatch'), format(report.false_dispatch)],
        ]
      : [
          [t('modelEval.businessCoverage'), percent(report[stage].business_coverage)],
          [t('modelEval.business'), format(report.business)],
          [t('modelEval.automatic'), format(report[stage].automatic)],
          [t('modelEval.correct'), format(report[stage].correct)],
        ];
  const rows = 'macro_f1' in report ? report.per_class : report[stage].full_per_class;
  const order = summary.data?.categories.map((row) => row.category) ?? [];
  const codes = [...new Set([...order.filter((code) => rows[code]), ...Object.keys(rows)])];
  return (
    <>
      <div className={styles.header}>
        <h2>{t('modelEval.results')}</h2>
        {snapshot && (
          <Segmented<'first' | 'latest'>
            aria-label={t('modelEval.stage')}
            value={stage}
            onChange={setStage}
            options={[
              { value: 'first', label: t('modelEval.first') },
              { value: 'latest', label: t('modelEval.latest') },
            ]}
          />
        )}
      </div>
      <dl className={styles.metrics} data-line={line}>
        {metrics.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <p className={styles.note}>
        {t(snapshot ? 'modelEval.platformNote' : 'modelEval.licenseNote')}
      </p>
      <table className={styles.table} data-line={line}>
        <thead>
          <tr>
            <th scope="col">{t('datasets.category')}</th>
            <th scope="col">{t('modelEval.support')}</th>
            <th scope="col">{t('modelEval.precision')}</th>
            <th scope="col">{t('modelEval.recall')}</th>
            {snapshot && <th scope="col">{t('modelEval.autoF1')}</th>}
            <th scope="col">{snapshot ? t('modelEval.fullF1') : 'F1'}</th>
          </tr>
        </thead>
        <tbody>
          {codes.map((code) => {
            const row = rows[code];
            if (!row) return null;
            const auto = snapshot?.automatic_per_class[code];
            return (
              <tr key={code}>
                <th scope="row">{category(code)}</th>
                <td data-label={t('modelEval.support')}>{format(row.support)}</td>
                <td data-label={t('modelEval.precision')}>{percent(row.precision)}</td>
                <td data-label={t('modelEval.recall')}>{percent(row.recall)}</td>
                {snapshot && (
                  <td data-label={t('modelEval.autoF1')}>
                    {auto && (auto.support || auto.predicted) ? score(auto.f1) : '–'}
                  </td>
                )}
                <td data-label={snapshot ? t('modelEval.fullF1') : 'F1'}>
                  <strong>{score(row.f1)}</strong>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </>
  );
}
