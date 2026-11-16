import { Segmented } from 'antd';
import dayjs from 'dayjs';
import { LineChart as LineChartIcon } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { TrendWeeks } from '@/api/metrics';
import { TREND_WEEKS, useMetricsTrend } from '@/api/metrics';
import { ListEmpty } from '@/components/ListPanel';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';
import settingsStyles from '@/pages/settings/SettingsPage.module.css';
import { SectionError, SectionHead, SectionLoading } from '@/pages/settings/SettingsParts';

import type { Plot, Series } from './improvementState';
import { ceilingOf, linePath, xAt, yAt } from './improvementState';
import styles from './OptimizationPage.module.css';

const PLOT: Plot = { width: 640, height: 220, pad: { top: 12, right: 16, bottom: 28, left: 48 } };
const WEEKLY = ['correction_rate', 'review_rate', 'low_confidence_share'] as const;
const SCORES = ['macro_f1', 'ad_false_kill_rate'] as const;

/** Weekly operating measures and the evaluation scores over time. */
export function TrendSection() {
  const { t } = useTranslation();
  const format = useFormat();
  const [weeks, setWeeks] = useState<TrendWeeks>(8);
  const trend = useMetricsTrend(weeks);

  if (!trend.data) {
    return trend.error ? (
      <SectionError
        error={trend.error}
        onRetry={() => void trend.refetch()}
        retrying={trend.isFetching}
      />
    ) : (
      <SectionLoading cards={2} />
    );
  }

  const { weeks: points, evaluations } = trend.data;
  const weekly: Series[] = WEEKLY.map((key) => ({
    key,
    values: points.map((point) => point[key]),
  }));
  const scores: Series[] = SCORES.map((key) => ({
    key,
    values: evaluations.map((run) => run[key]),
  }));

  return (
    <>
      <Panel index={0} className={settingsStyles.card} aria-labelledby="optimization-trend">
        <SectionHead
          id="optimization-trend"
          title={t('optimization.trend.title')}
          hint={t('optimization.trend.hint')}
          extra={
            <Segmented<TrendWeeks>
              size="small"
              value={weeks}
              onChange={setWeeks}
              aria-label={t('optimization.trend.range')}
              options={TREND_WEEKS.map((value) => ({
                value,
                label: t('optimization.trend.weeks', { count: value }),
              }))}
            />
          }
        />
        <LineChart
          title={t('optimization.trend.title')}
          labels={points.map((point) =>
            dayjs(point.week_start).format(t('optimization.trend.tick')),
          )}
          series={weekly}
          name={(key) => t(`optimization.trend.series.${key as (typeof WEEKLY)[number]}`)}
          format={format.ratio}
        />
        <div className={styles.tableScroll}>
          <table className={styles.scores}>
            <thead>
              <tr>
                <th scope="col">{t('optimization.trend.week')}</th>
                <th scope="col">{t('optimization.trend.visible')}</th>
                {WEEKLY.map((key) => (
                  <th key={key} scope="col">
                    {t(`optimization.trend.series.${key}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...points].reverse().map((point) => (
                <tr key={point.week_start}>
                  <th scope="row">{dayjs(point.week_start).format(t('threads.formats.day'))}</th>
                  <td>{format.number(point.visible)}</td>
                  {WEEKLY.map((key) => {
                    const value = point[key];
                    return <td key={key}>{value === null ? '—' : format.ratio(value)}</td>;
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
      <Panel index={1} className={settingsStyles.card} aria-labelledby="optimization-scores">
        <SectionHead
          id="optimization-scores"
          title={t('optimization.trend.scores')}
          hint={t('optimization.trend.scoresHint')}
        />
        {evaluations.length === 0 ? (
          <ListEmpty
            icon={LineChartIcon}
            title={t('optimization.trend.noScores')}
            hint={t('optimization.trend.noScoresHint')}
          />
        ) : (
          <LineChart
            title={t('optimization.trend.scores')}
            labels={evaluations.map((run) =>
              dayjs(run.created_at).format(t('optimization.trend.tick')),
            )}
            series={scores}
            name={(key) => t(`optimization.evaluation.scores.${key as (typeof SCORES)[number]}`)}
            format={(value) => format.ratio(value)}
            ceiling={1}
            marks={evaluations.map((run) => run.active)}
            markLabel={t('optimization.trend.active')}
          />
        )}
      </Panel>
    </>
  );
}

interface LineChartProps {
  title: string;
  labels: string[];
  series: Series[];
  name: (key: string) => string;
  format: (value: number) => string;
  ceiling?: number;
  /** Points to ring, such as runs of the active configuration. */
  marks?: boolean[];
  markLabel?: string;
}

function LineChart({
  title,
  labels,
  series,
  name,
  format,
  ceiling,
  marks,
  markLabel,
}: LineChartProps) {
  const top = ceiling ?? ceilingOf(series);
  const ticks = [0, top / 2, top];
  const every = Math.max(1, Math.ceil(labels.length / 8));
  return (
    <figure className={styles.chart}>
      <ul className={styles.legend}>
        {series.map(({ key }, index) => (
          <li key={key} data-series={index}>
            {name(key)}
          </li>
        ))}
        {marks?.some(Boolean) && markLabel && <li data-mark>{markLabel}</li>}
      </ul>
      <svg
        viewBox={`0 0 ${PLOT.width} ${PLOT.height}`}
        role="img"
        aria-label={title}
        className={styles.chartSvg}
      >
        {ticks.map((tick) => {
          const y = yAt(PLOT, tick, top);
          return (
            <g key={tick} className={styles.grid}>
              <line x1={PLOT.pad.left} x2={PLOT.width - PLOT.pad.right} y1={y} y2={y} />
              <text x={PLOT.pad.left - 8} y={y} dy="0.32em" textAnchor="end">
                {format(tick)}
              </text>
            </g>
          );
        })}
        {labels.map((label, index) =>
          index % every === 0 || index === labels.length - 1 ? (
            <text
              key={`${label}-${index}`}
              className={styles.tick}
              x={xAt(PLOT, index, labels.length)}
              y={PLOT.height - 8}
              textAnchor="middle"
            >
              {label}
            </text>
          ) : null,
        )}
        {series.map(({ key, values }, index) => (
          <g key={key} data-series={index} className={styles.series}>
            <path d={linePath(PLOT, values, top)} />
            {values.map((value, point) =>
              value === null ? null : (
                <circle
                  key={point}
                  cx={xAt(PLOT, point, values.length)}
                  cy={yAt(PLOT, value, top)}
                  r={marks?.[point] ? 5 : 3}
                  data-mark={marks?.[point] || undefined}
                >
                  <title>{`${labels[point]} · ${name(key)}: ${format(value)}`}</title>
                </circle>
              ),
            )}
          </g>
        ))}
      </svg>
    </figure>
  );
}
