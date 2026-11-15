import { Button } from 'antd';
import dayjs from 'dayjs';
import {
  CalendarRange,
  CheckCircle2,
  CloudOff,
  FilterX,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import type { CategoryTrend, WeeklyDigest } from '@/api/digests';
import { useWeeklyDigest } from '@/api/digests';
import type { Priority } from '@/api/overview';
import { describeError } from '@/app/errorMessage';
import { AnimatedNumber } from '@/components/AnimatedNumber';
import { PageHeader } from '@/components/PageHeader';
import { Panel, PanelHeader } from '@/components/Panel';
import { StatusScreen } from '@/components/StatusScreen';
import { useFormat } from '@/i18n/format';
import { todayIn } from '@/pages/overview/chart';

import { DigestFilterBar } from './DigestFilterBar';
import { DigestItemList } from './DigestItemList';
import styles from './DigestPage.module.css';
import { DigestSkeleton, EmptyDigest, ExcludedPanel, PriorityNote, ScopeBar } from './DigestParts';
import type { DigestFilters } from './digestState';
import { readDigestFilters, readWeek, writeDigestFilters } from './digestState';
import { PeriodNavigator } from './PeriodNavigator';

/** A week's digest with the week before for comparison; the week and scope live in the URL. */
export function WeeklyDigestPage() {
  const { t } = useTranslation();
  const [search, setSearch] = useSearchParams();
  const week = readWeek(search);
  const filters = readDigestFilters(search);
  const digest = useWeeklyDigest({ week, ...filters });
  const { data } = digest;
  const today = data ? todayIn(data.timezone) : undefined;

  const write = (monday: string | undefined, next: DigestFilters) => {
    const params = new URLSearchParams();
    if (monday) params.set('week', monday);
    writeDigestFilters(params, next);
    setSearch(params, { replace: true });
  };
  const update = (changes: Partial<DigestFilters>) => write(week, { ...filters, ...changes });
  const categoryName = data?.category_counts.find((c) => c.category === filters.category)?.name;

  return (
    <>
      <PageHeader
        title={t('pages.weeklyDigest.title')}
        description={t('pages.weeklyDigest.description')}
        extra={
          <PeriodNavigator
            unit="week"
            value={week ?? data?.week_start}
            today={today}
            onChange={(monday) => write(monday, filters)}
          />
        }
      />
      <DigestFilterBar value={filters} onChange={update} />

      {data ? (
        <div className={styles.dashboard} data-refreshing={digest.isPlaceholderData || undefined}>
          <ScopeBar
            period={t('digests.formats.weekRange', {
              start: dayjs(data.week_start).format(t('digests.formats.short')),
              end: dayjs(data.week_end).format(t('digests.formats.long')),
            })}
            scope={data.scope}
            categoryName={categoryName}
            timezone={data.timezone}
          />
          <div className={styles.layout}>
            <div className={styles.main}>
              <Unreplied
                items={data.unreplied_high}
                categories={data.category_counts}
                priorities={filters.priorities}
                onShowAll={() => update({ priorities: [] })}
              />
              <CategoryComparison counts={data.category_counts} />
            </div>
            <aside className={styles.aside} aria-label={t('digests.weekly.asideLabel')}>
              <WeekTotal data={data} />
              <ExcludedPanel
                index={1}
                excluded={data.excluded}
                from={data.week_start}
                to={data.week_end}
                groupId={filters.groupId}
              />
            </aside>
          </div>
        </div>
      ) : digest.error ? (
        <StatusScreen
          icon={CloudOff}
          tone="danger"
          title={t('digests.weekly.error')}
          description={describeError(digest.error, t)}
          actions={
            <Button
              type="primary"
              loading={digest.isFetching}
              onClick={() => void digest.refetch()}
            >
              {t('list.retry')}
            </Button>
          }
        />
      ) : (
        <DigestSkeleton label={t('digests.weekly.loading')} />
      )}
    </>
  );
}

function WeekTotal({ data }: { data: WeeklyDigest }) {
  const { t } = useTranslation();
  const format = useFormat();
  const change = data.total - data.previous_total;
  const trend = change > 0 ? 'up' : change < 0 ? 'down' : 'same';
  const TrendIcon = change < 0 ? TrendingDown : TrendingUp;
  return (
    <Panel index={0} tone="accent" className={styles.hero}>
      <div className={styles.heroHead}>
        <span className={styles.heroIcon} aria-hidden="true">
          <CalendarRange size={16} />
        </span>
        <p className={styles.heroLabel}>{t('digests.weekly.total')}</p>
      </div>
      <div className={styles.heroValueRow}>
        <AnimatedNumber value={data.total} className={styles.heroValue} />
        <span className={styles.delta} data-trend={trend}>
          {trend !== 'same' && <TrendIcon size={13} aria-hidden="true" />}
          {t(`digests.weekly.delta.${trend}`, { count: format.number(Math.abs(change)) })}
        </span>
      </div>
      <p className={styles.heroHint}>
        {t('digests.weekly.previous', { count: format.number(data.previous_total) })}
      </p>
    </Panel>
  );
}

interface UnrepliedProps {
  items: WeeklyDigest['unreplied_high'];
  categories: CategoryTrend[];
  priorities: Priority[];
  onShowAll: () => void;
}

/** High-priority threads still waiting for a reply when the week ended. */
function Unreplied({ items, categories, priorities, onShowAll }: UnrepliedProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const names = new Map(categories.map((c) => [c.category, c.name]));
  const hidesHigh = priorities.length > 0 && !priorities.includes('high');
  return (
    <Panel
      index={1}
      className={styles.section}
      data-priority="high"
      aria-labelledby="weekly-unreplied"
    >
      <PanelHeader
        id="weekly-unreplied"
        title={t('digests.weekly.unreplied.title')}
        subtitle={t('digests.weekly.unreplied.subtitle')}
        extra={
          items.length > 0 && (
            <span className={styles.sectionCount}>{format.number(items.length)}</span>
          )
        }
      />
      <PriorityNote priorities={priorities}>{t('digests.weekly.priorityNote')}</PriorityNote>
      {items.length > 0 ? (
        <DigestItemList items={items} categoryNames={names} when="week" />
      ) : hidesHigh ? (
        <EmptyDigest
          icon={<FilterX size={22} />}
          title={t('digests.weekly.unreplied.hidden')}
          hint={t('digests.weekly.unreplied.hiddenHint')}
          action={<Button onClick={onShowAll}>{t('digests.showAllPriorities')}</Button>}
        />
      ) : (
        <EmptyDigest
          icon={<CheckCircle2 size={22} />}
          title={t('digests.weekly.unreplied.none')}
          hint={t('digests.weekly.unreplied.noneHint')}
        />
      )}
    </Panel>
  );
}

/** Threads per category against the week before; categories quiet in both weeks are folded. */
function CategoryComparison({ counts }: { counts: CategoryTrend[] }) {
  const { t } = useTranslation();
  const format = useFormat();
  const active = counts.filter((c) => c.count > 0 || c.previous > 0);
  const peak = Math.max(1, ...active.flatMap((c) => [c.count, c.previous]));
  return (
    <Panel index={2} aria-labelledby="weekly-categories">
      <PanelHeader
        id="weekly-categories"
        title={t('digests.weekly.categories.title')}
        subtitle={t('digests.weekly.categories.subtitle')}
        extra={
          <span className={styles.legend} aria-hidden="true">
            <span data-series="current">{t('digests.weekly.categories.current')}</span>
            <span data-series="previous">{t('digests.weekly.categories.previousWeek')}</span>
          </span>
        }
      />
      {active.length > 0 ? (
        <table className={styles.comparison}>
          <thead>
            <tr>
              <th scope="col">{t('digests.weekly.categories.category')}</th>
              <th
                scope="col"
                className={styles.barsCell}
                aria-label={t('digests.weekly.categories.chart')}
              />
              <th scope="col">{t('digests.weekly.categories.current')}</th>
              <th scope="col">{t('digests.weekly.categories.previousWeek')}</th>
              <th scope="col">{t('digests.weekly.categories.change')}</th>
            </tr>
          </thead>
          <tbody>
            {active.map((c) => {
              const change = c.count - c.previous;
              return (
                <tr key={c.category}>
                  <th scope="row">{c.name}</th>
                  <td className={styles.barsCell} aria-hidden="true">
                    <span className={styles.bar} data-series="current">
                      <span style={{ width: `${(c.count / peak) * 100}%` }} />
                    </span>
                    <span className={styles.bar} data-series="previous">
                      <span style={{ width: `${(c.previous / peak) * 100}%` }} />
                    </span>
                  </td>
                  <td className={styles.number}>{format.number(c.count)}</td>
                  <td className={styles.number} data-muted>
                    {format.number(c.previous)}
                  </td>
                  <td>
                    <span
                      className={styles.change}
                      data-trend={change > 0 ? 'up' : change < 0 ? 'down' : 'same'}
                    >
                      {change > 0 ? '+' : change < 0 ? '−' : '±'}
                      {format.number(Math.abs(change))}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : (
        <p className={styles.quiet}>{t('digests.weekly.categories.empty')}</p>
      )}
      {active.length > 0 && active.length < counts.length && (
        <p className={styles.quiet}>
          {t('digests.weekly.categories.folded', { count: counts.length - active.length })}
        </p>
      )}
    </Panel>
  );
}
