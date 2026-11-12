import dayjs from 'dayjs';
import type { CSSProperties, RefObject } from 'react';
import { useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { Priority, TrendPoint } from '@/api/overview';
import { PRIORITIES } from '@/api/overview';
import { useFormat } from '@/i18n/format';

import { niceScale } from './chart';
import styles from './TrendChart.module.css';

type Series = Priority | 'excluded';

const SERIES: readonly Series[] = [...PRIORITIES, 'excluded'];

function useElementSize(ref: RefObject<HTMLElement | null>) {
  const [size, setSize] = useState({ width: 0, height: 0 });
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => {
      if (!entry) return;
      const { width, height } = entry.contentRect;
      setSize((prev) =>
        prev.width === width && prev.height === height ? prev : { width, height },
      );
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref]);
  return size;
}

interface TrendChartProps {
  /** Oldest first; the last point is the selected day. */
  points: TrendPoint[];
  onSelect: (date: string) => void;
}

export function TrendChart({ points, onSelect }: TrendChartProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const [hidden, setHidden] = useState<ReadonlySet<Series>>(new Set());
  const [active, setActive] = useState<number | null>(null);
  const plot = useRef<HTMLDivElement>(null);
  const size = useElementSize(plot);

  const priorities = PRIORITIES.filter((p) => !hidden.has(p));
  const showExcluded = !hidden.has('excluded');
  const stacks = points.map((point) => priorities.reduce((sum, p) => sum + point[p], 0));
  const peak = Math.max(0, ...stacks, ...(showExcluded ? points.map((p) => p.excluded) : []));
  const scale = niceScale(peak);
  const percent = (value: number) => (value / scale.max) * 100;
  const empty = points.every((p) => p.total === 0 && p.excluded === 0);
  const last = points.length - 1;

  const toggle = (series: Series) =>
    setHidden((prev) => {
      const next = new Set(prev);
      if (!next.delete(series)) next.add(series);
      return next;
    });

  const label = (series: Series) =>
    series === 'excluded' ? t('overview.trend.excluded') : t(`priorities.${series}`);

  const linePoints = points.map((point, i) => ({
    x: ((i + 0.5) / points.length) * size.width,
    y: size.height - (percent(point.excluded) / 100) * size.height,
  }));
  const linePath = linePoints.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x} ${p.y}`).join(' ');
  const activePoint = active === null ? undefined : points[active];

  return (
    <div className={styles.chart}>
      <div className={styles.legend} role="group" aria-label={t('overview.trend.legend')}>
        {SERIES.map((series) => (
          <button
            key={series}
            type="button"
            className={styles.legendItem}
            data-series={series}
            aria-pressed={!hidden.has(series)}
            onClick={() => toggle(series)}
          >
            <span className={styles.swatch} aria-hidden="true" />
            {label(series)}
          </button>
        ))}
      </div>

      <div className={styles.body}>
        <div className={styles.axis} aria-hidden="true">
          {scale.ticks.map((tick) => (
            <span key={tick} className={styles.axisTick} style={{ bottom: `${percent(tick)}%` }}>
              {format.number(tick)}
            </span>
          ))}
        </div>

        <div className={styles.plotWrap}>
          <div className={styles.plot} ref={plot}>
            {scale.ticks.map((tick) => (
              <span
                key={tick}
                className={styles.gridline}
                data-base={tick === 0 || undefined}
                style={{ bottom: `${percent(tick)}%` }}
                aria-hidden="true"
              />
            ))}

            <ol
              className={styles.columns}
              aria-label={t('overview.trend.title')}
              onPointerLeave={() => setActive(null)}
            >
              {points.map((point, i) => {
                const day = dayjs(point.date);
                const selected = i === last;
                return (
                  <li
                    key={point.date}
                    className={styles.column}
                    data-selected={selected || undefined}
                    data-active={active === i || undefined}
                  >
                    <button
                      type="button"
                      className={styles.hit}
                      aria-label={t('overview.trend.day', {
                        date: day.format(t('overview.formats.tooltip')),
                        total: point.total,
                        excluded: point.excluded,
                      })}
                      aria-current={selected ? 'date' : undefined}
                      onClick={() => !selected && onSelect(point.date)}
                      onPointerEnter={() => setActive(i)}
                      onFocus={() => setActive(i)}
                      onBlur={() => setActive((prev) => (prev === i ? null : prev))}
                    >
                      <span
                        className={styles.stack}
                        style={{ height: `${percent(stacks[i]!)}%`, '--i': i } as CSSProperties}
                      >
                        {priorities.map(
                          (p) =>
                            point[p] > 0 && (
                              <span
                                key={p}
                                className={styles.segment}
                                data-series={p}
                                style={{ flexGrow: point[p] }}
                              />
                            ),
                        )}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ol>

            {showExcluded && size.width > 0 && (
              <svg
                className={styles.line}
                width={size.width}
                height={size.height}
                aria-hidden="true"
              >
                <path
                  key={points.map((p) => p.excluded).join(',')}
                  className={styles.linePath}
                  d={linePath}
                  pathLength={1}
                />
                {linePoints.map((p, i) => (
                  <circle
                    key={points[i]!.date}
                    className={styles.lineDot}
                    data-active={active === i || undefined}
                    cx={p.x}
                    cy={p.y}
                    r={active === i ? 4.5 : 3}
                  />
                ))}
              </svg>
            )}

            {empty && <div className={styles.empty}>{t('overview.trend.empty')}</div>}

            {activePoint && active !== null && (
              <div
                className={styles.tooltip}
                data-align={active < 2 ? 'start' : active > last - 2 ? 'end' : 'center'}
                style={{ left: `${((active + 0.5) / points.length) * 100}%` }}
                aria-hidden="true"
              >
                <div className={styles.tooltipDate}>
                  {dayjs(activePoint.date).format(t('overview.formats.tooltip'))}
                </div>
                {SERIES.map((series) => (
                  <div key={series} className={styles.tooltipRow} data-series={series}>
                    <span className={styles.swatch} aria-hidden="true" />
                    <span className={styles.tooltipLabel}>{label(series)}</span>
                    <span className="tabular">{format.number(activePoint[series])}</span>
                  </div>
                ))}
                <div className={styles.tooltipTotal}>
                  <span>{t('overview.trend.total')}</span>
                  <span className="tabular">{format.number(activePoint.total)}</span>
                </div>
              </div>
            )}
          </div>

          <ol className={styles.ticks} aria-hidden="true">
            {points.map((point, i) => {
              const day = dayjs(point.date);
              return (
                <li
                  key={point.date}
                  data-selected={i === last || undefined}
                  data-weekend={day.day() === 0 || day.day() === 6 || undefined}
                >
                  {day.format(t('overview.formats.short'))}
                </li>
              );
            })}
          </ol>
        </div>
      </div>
    </div>
  );
}
