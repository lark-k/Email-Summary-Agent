import { Segmented } from 'antd';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { BusinessLine } from '@/api/annotations';
import { useDatasetSummary } from '@/api/datasets';
import type { Stage } from '@/api/modelComparison';
import type { Matrix, Scores } from '@/api/modelEvaluations';
import { useFormat } from '@/i18n/format';

import { useDisplay } from '../datasetState';
import { type Drill, sortedCodes } from './reportState';
import styles from './Evaluations.module.css';
import ui from './Reports.module.css';

export function StagePicker({
  stage,
  onChange,
}: {
  stage: Stage;
  onChange: (value: Stage) => void;
}) {
  const { t } = useTranslation();
  return (
    <Segmented<Stage>
      aria-label={t('modelEval.stage')}
      value={stage}
      onChange={onChange}
      options={[
        { value: 'first', label: t('modelEval.first') },
        { value: 'latest', label: t('modelEval.latest') },
      ]}
    />
  );
}

export function ClassTable({
  line,
  rows,
  automatic,
  drill,
  drillAuto,
}: {
  line: BusinessLine;
  rows: Record<string, Scores>;
  automatic?: Record<string, Scores>;
  drill?: Drill;
  drillAuto?: Drill;
}) {
  const { t } = useTranslation();
  const summary = useDatasetSummary(line);
  const { category, format, percent } = useDisplay(line, summary.data?.categories);
  const { score } = useFormat();
  const codes = sortedCodes(rows, summary.data?.categories.map((row) => row.category) ?? []);
  return (
    <table className={styles.table} data-line={line}>
      <thead>
        <tr>
          <th scope="col">{t('datasets.category')}</th>
          <th scope="col">{t('modelEval.support')}</th>
          <th scope="col">{t('modelEval.precision')}</th>
          <th scope="col">{t('modelEval.recall')}</th>
          {automatic && <th scope="col">{t('modelEval.autoF1')}</th>}
          <th scope="col">{automatic ? t('modelEval.fullF1') : 'F1'}</th>
        </tr>
      </thead>
      <tbody>
        {codes.map((code) => {
          const row = rows[code];
          if (!row) return null;
          const auto = automatic?.[code];
          const autoValue = auto && (auto.support || auto.predicted) ? score(auto.f1) : '–';
          const value = row.support || row.predicted ? score(row.f1) : '–';
          return (
            <tr key={code}>
              <th scope="row">
                {drill && (row.support || row.predicted) ? (
                  <Link to={drill(row.support ? { expected: code } : { predicted: code })}>
                    {category(code)}
                  </Link>
                ) : (
                  category(code)
                )}
              </th>
              <td data-label={t('modelEval.support')}>{format(row.support)}</td>
              <td data-label={t('modelEval.precision')}>
                {row.predicted ? percent(row.precision) : '–'}
              </td>
              <td data-label={t('modelEval.recall')}>{row.support ? percent(row.recall) : '–'}</td>
              {automatic && (
                <td data-label={t('modelEval.autoF1')}>
                  {drillAuto && auto && (auto.support || auto.predicted) ? (
                    <Link to={drillAuto(auto.support ? { expected: code } : { predicted: code })}>
                      {autoValue}
                    </Link>
                  ) : (
                    autoValue
                  )}
                </td>
              )}
              <td data-label={automatic ? t('modelEval.fullF1') : 'F1'}>
                <strong>{value}</strong>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export function Confusion({
  line,
  matrix,
  drill,
}: {
  line: BusinessLine;
  matrix: Matrix;
  drill?: Drill;
}) {
  const { t } = useTranslation();
  const summary = useDatasetSummary(line);
  const { category, format } = useDisplay(line, summary.data?.categories);
  const order = summary.data?.categories.map((row) => row.category) ?? [];
  const label = (code: string) => (code === 'review' ? t('comparison.review') : category(code));
  const expected = sortedCodes(matrix, order);
  const columns = [...new Set(Object.values(matrix).flatMap((row) => Object.keys(row)))];
  const predicted = [
    ...expected.filter((code) => columns.includes(code)),
    ...columns.filter((code) => !expected.includes(code)),
  ];
  return (
    <div className={ui.matrixBlock}>
      <div className={styles.spread}>
        <span>{t('comparison.axes')}</span>
        <span className={ui.legend}>
          <i />
          {t('datasets.result.correct')}
          <i />
          {t('comparison.offDiagonal')}
        </span>
      </div>
      <div className={ui.scroll} role="region" aria-label={t('comparison.confusion')} tabIndex={0}>
        <table className={ui.matrix} style={{ minWidth: 118 + 63 * predicted.length }}>
          <thead>
            <tr>
              <th scope="col">{t('comparison.axisLabel')}</th>
              {predicted.map((code) => (
                <th scope="col" key={code}>
                  {label(code)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {expected.map((truth) => {
              const row = matrix[truth]!;
              const support = Object.values(row).reduce((a, b) => a + b, 0);
              return (
                <tr key={truth}>
                  <th scope="row">
                    {drill && support ? (
                      <Link to={drill({ expected: truth })}>{label(truth)}</Link>
                    ) : (
                      label(truth)
                    )}
                  </th>
                  {predicted.map((code) => {
                    const n = row[code] ?? 0;
                    const match = truth === code;
                    const title = t('comparison.cell', {
                      truth: label(truth),
                      prediction: label(code),
                      amount: format(n),
                    });
                    return (
                      <td
                        key={code}
                        data-match={match}
                        title={title}
                        style={
                          n
                            ? {
                                backgroundColor:
                                  'rgba(' +
                                  (match ? '79,70,229,' : '217,119,6,') +
                                  (0.085 + (0.21 * n) / support) +
                                  ')',
                              }
                            : undefined
                        }
                      >
                        {drill && n ? (
                          <Link to={drill({ expected: truth, predicted: code })} aria-label={title}>
                            {format(n)}
                          </Link>
                        ) : (
                          <span aria-label={title}>{n ? format(n) : '–'}</span>
                        )}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <span className={styles.note}>
        {t(drill ? 'comparison.matrixHint' : 'comparison.historyMatrixHint')}
      </span>
    </div>
  );
}
