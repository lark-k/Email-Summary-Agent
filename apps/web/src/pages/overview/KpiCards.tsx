import type { LucideIcon } from 'lucide-react';
import {
  ChevronsDown,
  ChevronsUp,
  Equal,
  MessagesSquare,
  Minus,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import type { CSSProperties } from 'react';
import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { Overview, Priority } from '@/api/overview';
import { PRIORITIES } from '@/api/overview';
import { AnimatedNumber } from '@/components/AnimatedNumber';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';

import { sparkline } from './chart';
import styles from './KpiCards.module.css';

const PRIORITY_ICONS: Record<Priority, LucideIcon> = {
  high: ChevronsUp,
  medium: Equal,
  low: ChevronsDown,
};

const SPARK_WIDTH = 240;
const SPARK_HEIGHT = 56;

export function KpiCards({
  data,
  priorityLink,
}: {
  data: Overview;
  /** The thread list for one priority on the overview's day and scope. */
  priorityLink: (priority: Priority) => string;
}) {
  return (
    <div className={styles.kpis}>
      <TotalCard data={data} />
      {PRIORITIES.map((priority, i) => (
        <PriorityCard
          key={priority}
          data={data}
          priority={priority}
          index={i + 1}
          href={priorityLink(priority)}
        />
      ))}
    </div>
  );
}

function TotalCard({ data }: { data: Overview }) {
  const { t } = useTranslation();
  const format = useFormat();
  const gradient = useId();
  const labelId = useId();
  const totals = data.trend.map((p) => p.total);
  const spark = sparkline(totals, SPARK_WIDTH, SPARK_HEIGHT);
  const previous = data.trend.at(-2);
  const delta = previous ? data.total - previous.total : null;
  const fortnight = totals.reduce((sum, n) => sum + n, 0);
  const trend = delta === null || delta === 0 ? 'same' : delta > 0 ? 'up' : 'down';
  const TrendIcon = { up: TrendingUp, down: TrendingDown, same: Minus }[trend];

  return (
    <Panel index={0} tone="accent" className={styles.hero} aria-labelledby={labelId}>
      <div className={styles.heroGlow} aria-hidden="true" />
      <div className={styles.heroHead}>
        <span className={styles.heroIcon} aria-hidden="true">
          <MessagesSquare size={17} />
        </span>
        <h2 id={labelId} className={styles.heroLabel}>
          {t('overview.kpi.total')}
        </h2>
      </div>
      <div className={styles.heroValueRow}>
        <AnimatedNumber value={data.total} className={styles.heroValue} />
        {delta !== null && (
          <span className={styles.delta} data-trend={trend}>
            <TrendIcon size={13} aria-hidden="true" />
            {t(`overview.kpi.delta.${trend}`, { count: format.number(Math.abs(delta)) })}
          </span>
        )}
      </div>
      <p className={styles.heroHint}>{t('overview.kpi.totalHint')}</p>

      <div className={styles.spark} aria-hidden="true">
        <div className={styles.sparkPlot}>
          <svg viewBox={`0 0 ${SPARK_WIDTH} ${SPARK_HEIGHT}`} preserveAspectRatio="none">
            <defs>
              <linearGradient id={gradient} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0" stopColor="#fff" stopOpacity="0.35" />
                <stop offset="1" stopColor="#fff" stopOpacity="0" />
              </linearGradient>
            </defs>
            <path d={spark.area} fill={`url(#${gradient})`} />
            <path d={spark.line} className={styles.sparkLine} />
          </svg>
          <span
            className={styles.sparkDot}
            style={{
              left: `${(spark.last.x / SPARK_WIDTH) * 100}%`,
              top: `${(spark.last.y / SPARK_HEIGHT) * 100}%`,
            }}
          />
        </div>
      </div>
      <p className={styles.heroFoot}>
        {t('overview.kpi.fortnight', { count: format.number(fortnight) })}
      </p>
    </Panel>
  );
}

interface PriorityCardProps {
  data: Overview;
  priority: Priority;
  index: number;
  href: string;
}

function PriorityCard({ data, priority, index, href }: PriorityCardProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const labelId = useId();
  const count = data.priorities.find((p) => p.priority === priority)?.count ?? 0;
  const series = data.trend.map((p) => p[priority]);
  const peak = Math.max(1, ...series);
  const Icon = PRIORITY_ICONS[priority];
  const share = data.total > 0 ? count / data.total : null;
  const label = t('overview.kpi.priority', { priority: t(`priorities.${priority}`) });

  return (
    <Panel
      index={index}
      className={styles.priority}
      data-priority={priority}
      aria-labelledby={labelId}
    >
      <Link to={href} className={styles.cardLink} aria-label={t('overview.kpi.open', { label })}>
        <div className={styles.priorityHead}>
          <span className={styles.priorityIcon} aria-hidden="true">
            <Icon size={15} strokeWidth={2.2} />
          </span>
          <h2 id={labelId} className={styles.priorityLabel}>
            {label}
          </h2>
        </div>
        <AnimatedNumber value={count} className={styles.priorityValue} />
        <p className={styles.share}>
          {share === null
            ? t('overview.kpi.noShare')
            : t('overview.kpi.share', { percent: format.percent(share) })}
        </p>
        <div className={styles.meter} aria-hidden="true">
          <span style={{ width: `${(share ?? 0) * 100}%` }} />
        </div>
        <div className={styles.bars} aria-hidden="true">
          {series.map((value, i) => (
            <span
              key={data.trend[i]!.date}
              data-last={i === series.length - 1 || undefined}
              style={{ height: `${Math.max(6, (value / peak) * 100)}%`, '--i': i } as CSSProperties}
            />
          ))}
        </div>
      </Link>
    </Panel>
  );
}
