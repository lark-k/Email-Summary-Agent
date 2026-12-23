import { Segmented, Select, Spin } from 'antd';
import dayjs from 'dayjs';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { useDatasetSummary } from '@/api/datasets';
import { type ClassScores, type Stage, useDeployment, useVersions } from '@/api/modelComparison';
import type { EvaluationDetail } from '@/api/modelEvaluations';
import { useFormat } from '@/i18n/format';

import { useDisplay } from '../datasetState';
import { LoadError } from '../shared';
import { shortVersion } from '../trainingState';
import { caseUrl, comparable, reportUrl, sortedCodes } from './reportState';
import styles from './Evaluations.module.css';
import ui from './Reports.module.css';

interface Point {
  label: string;
  date: string;
  value: number | null;
  link: string;
}

function Trend({
  points,
  name,
  format,
  coverage,
}: {
  points: Point[];
  name: string;
  format: (value: number) => string;
  coverage: boolean;
}) {
  const { t } = useTranslation();
  const { number } = useFormat();
  const first = points[0]?.value;
  const last = points.at(-1)?.value;
  const change = typeof first === 'number' && typeof last === 'number' ? last - first : undefined;
  const step = 100 / points.length;
  return (
    <div className={ui.trend}>
      <div className={ui.trendSummary}>
        <span>{name}</span>
        <strong>{last != null ? format(last) : '–'}</strong>
        <span>{t('comparison.newest')}</span>
        {change !== undefined && (
          <b data-up={change >= 0}>
            {t('comparison.change')} {change > 0 ? '+' : ''}
            {coverage
              ? t('comparison.points', { value: number(Math.round(change * 1000) / 10) })
              : format(change)}
          </b>
        )}
      </div>
      <div className={ui.trendScroll}>
        <div
          role="group"
          aria-label={name}
          className={ui.plot}
          style={{ minWidth: points.length * 94 }}
        >
          <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden>
            {[0, 25, 50, 75, 100].map((y) => (
              <line key={y} x1={0} x2={100} y1={y} y2={y} vectorEffect="non-scaling-stroke" />
            ))}
            {points.map((point, i) => {
              const last = points[i - 1]?.value;
              if (point.value == null || last == null) return null;
              return (
                <line
                  key={point.label}
                  className={ui.line}
                  x1={(i - 0.5) * step}
                  y1={(1 - last) * 100}
                  x2={(i + 0.5) * step}
                  y2={(1 - point.value) * 100}
                  vectorEffect="non-scaling-stroke"
                />
              );
            })}
          </svg>
          {points.map(({ label, value, date, link }, i) => (
            <Link key={label} to={link} style={{ left: i * step + '%', width: step + '%' }}>
              <span
                className={ui.point}
                data-missing={value === null}
                style={{ bottom: (value ?? 0) * 100 + '%' }}
              >
                <b>{value === null ? '–' : format(value)}</b>
              </span>
              <span className={ui.tick}>
                {label}
                <small>{date}</small>
              </span>
            </Link>
          ))}
        </div>
      </div>
    </div>
  );
}

type ComparisonKind = 'full' | 'automatic';

export function VersionComparison({
  run,
  stage,
  kind,
  onKind,
}: {
  run: EvaluationDetail;
  stage: Stage;
  kind: ComparisonKind;
  onKind: (value: ComparisonKind) => void;
}) {
  const { t } = useTranslation();
  const line = run.bundle.business_line;
  const platform = line === 'platform';
  const versions = useVersions(line);
  const deployment = useDeployment();
  const summary = useDatasetSummary(line);
  const { category, percent } = useDisplay(line, summary.data?.categories);
  const { score } = useFormat();
  const [metric, setMetric] = useState('');
  if (versions.error) return <LoadError error={versions.error} retry={versions.refetch} />;
  if (!versions.data) return <Spin />;
  const models = comparable(versions.data, run).map((item) => {
    const { scores } = item;
    const main = 'macro_f1' in scores ? scores.macro_f1 : scores[stage].business_coverage;
    const classes: ClassScores = 'macro_f1' in scores ? scores.classes : scores[stage][kind];
    const active = deployment.data?.active.workflows[line].models.some(
      (m) => m.provider === 'f94' && m.version === item.bundle.sha256,
    );
    return { item, main, classes, active, link: reportUrl(line, item.id, 'classes', stage) };
  });
  const codes = sortedCodes(
    Object.assign({}, ...models.map((m) => m.classes)),
    summary.data?.categories.map((r) => r.category) ?? [],
  );
  const primary = t(platform ? 'modelEval.businessCoverage' : 'modelEval.macro');
  const points = models.map(({ item, link, main, classes }) => ({
    label: '#' + item.bundle.id,
    date: dayjs(item.bundle.trained_at).format('YY-MM-DD'),
    link,
    value: metric ? (classes[metric] ?? null) : main,
  }));
  const primaryFormat = platform ? percent : score;
  const date = (value: string) => dayjs(value).format('YYYY-MM-DD HH:mm');
  if (!models.length) return <p className={styles.note}>{t('comparison.waiting')}</p>;
  return (
    <>
      <div className={styles.header}>
        <p className={styles.note}>
          {t('comparison.scope', { versions: models.length, amount: run.eligible })}
        </p>
        {platform && (
          <Segmented<ComparisonKind>
            value={kind}
            onChange={onKind}
            options={[
              { value: 'full', label: t('modelEval.fullF1') },
              { value: 'automatic', label: t('modelEval.autoF1') },
            ]}
          />
        )}
      </div>
      {models.length > 1 ? (
        <>
          <div className={styles.header}>
            <h2>{t('comparison.trend')}</h2>
            <Select<string>
              aria-label={t('comparison.trendMetric')}
              style={{ width: 230, maxWidth: '100%' }}
              value={metric}
              onChange={setMetric}
              options={[
                { value: '', label: primary },
                ...codes.map((code) => ({ value: code, label: category(code) + ' · F1' })),
              ]}
            />
          </div>
          <Trend
            points={points}
            name={metric ? category(metric) + ' · F1' : primary}
            format={metric ? score : primaryFormat}
            coverage={platform && !metric}
          />
        </>
      ) : (
        <p className={ui.tip}>{t('comparison.needMore')}</p>
      )}
      <div className={ui.scroll} role="region" aria-label={t('comparison.comparison')} tabIndex={0}>
        <table className={ui.versions}>
          <thead>
            <tr>
              <th scope="col">{t('datasets.category')}</th>
              {models.map(({ item, link, active }) => (
                <th key={item.id} scope="col" data-selected={item.bundle.id === run.bundle.id}>
                  <Link to={link} title={item.bundle.sha256}>
                    #{item.bundle.id} · {shortVersion(item.bundle.sha256)}
                  </Link>
                  <small>{date(item.bundle.trained_at)}</small>
                  <small>
                    {t('modelEval.task', { id: item.id })}
                    {active && ' · ' + t('comparison.active')}
                  </small>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row">{primary}</th>
              {models.map(({ item, main }) => (
                <td key={item.id}>
                  <strong>{primaryFormat(main)}</strong>
                </td>
              ))}
            </tr>
            {codes.map((code) => {
              const values = models.map((m) => m.classes[code]);
              const best = Math.max(...values.map((n) => n ?? -1));
              const highlight = best > 0 && values.some((v) => v != null && v < best);
              return (
                <tr key={code}>
                  <th scope="row">{category(code)}</th>
                  {models.map(({ item, classes }) => {
                    const n = classes[code];
                    return (
                      <td key={item.id} data-best={highlight && n === best}>
                        {n == null ? (
                          '–'
                        ) : (
                          <Link
                            to={caseUrl(
                              line,
                              item.id,
                              { stage, mode: platform ? kind : 'raw', expected: code },
                              'comparison',
                              run.id,
                            )}
                            aria-label={category(code) + ' · #' + item.bundle.id + ' · ' + score(n)}
                          >
                            {score(n)}
                          </Link>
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
      <p className={styles.note}>{t('comparison.scoreHint')}</p>
    </>
  );
}
