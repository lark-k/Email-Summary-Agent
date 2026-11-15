import { Button } from 'antd';
import dayjs from 'dayjs';
import { CloudOff, FilterX, Inbox, Mail } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import type { PrioritySection } from '@/api/digests';
import { useDailyDigest } from '@/api/digests';
import type { CategoryCount } from '@/api/overview';
import { describeError } from '@/app/errorMessage';
import { AnimatedNumber } from '@/components/AnimatedNumber';
import { PageHeader } from '@/components/PageHeader';
import { Panel, PanelHeader } from '@/components/Panel';
import { StatusScreen } from '@/components/StatusScreen';
import { PriorityBadge } from '@/components/ThreadBadges';
import { useFormat } from '@/i18n/format';
import { parseDay, todayIn } from '@/pages/overview/chart';

import { DigestFilterBar } from './DigestFilterBar';
import { DigestItemList } from './DigestItemList';
import styles from './DigestPage.module.css';
import { DigestSkeleton, EmptyDigest, ExcludedPanel, PriorityNote, ScopeBar } from './DigestParts';
import type { DigestFilters } from './digestState';
import { activeDigestFilters, readDigestFilters, writeDigestFilters } from './digestState';
import { PeriodNavigator } from './PeriodNavigator';

/** A day's digest as the email lists it; the day and scope live in the URL. */
export function DailyDigestPage() {
  const { t } = useTranslation();
  const format = useFormat();
  const [search, setSearch] = useSearchParams();
  const date = parseDay(search.get('date'));
  const filters = readDigestFilters(search);
  const digest = useDailyDigest({ date, ...filters });
  const { data } = digest;
  const today = data ? todayIn(data.timezone) : undefined;

  const write = (day: string | undefined, next: DigestFilters) => {
    const params = new URLSearchParams();
    if (day) params.set('date', day);
    writeDigestFilters(params, next);
    setSearch(params, { replace: true });
  };
  const update = (changes: Partial<DigestFilters>) => write(date, { ...filters, ...changes });
  const categoryName = data?.category_counts.find((c) => c.category === filters.category)?.name;

  return (
    <>
      <PageHeader
        title={t('pages.dailyDigest.title')}
        description={t('pages.dailyDigest.description')}
        extra={
          <PeriodNavigator
            unit="day"
            value={date ?? data?.business_date}
            today={today}
            onChange={(day) => write(day, filters)}
          />
        }
      />
      <DigestFilterBar value={filters} onChange={update} />

      {data ? (
        <div className={styles.dashboard} data-refreshing={digest.isPlaceholderData || undefined}>
          <ScopeBar
            period={dayjs(data.business_date).format(t('digests.formats.day'))}
            scope={data.scope}
            categoryName={categoryName}
            timezone={data.timezone}
          />
          <div className={styles.layout}>
            <div className={styles.main}>
              <PriorityNote priorities={filters.priorities}>
                {t('digests.daily.priorityNote')}
              </PriorityNote>
              {data.sections.map((section, i) => (
                <SectionPanel key={section.priority} section={section} index={i + 1} />
              ))}
              {data.sections.length === 0 && (
                <Panel index={1} aria-label={t('digests.daily.emptyLabel')}>
                  {data.total === 0 ? (
                    <EmptyDigest
                      icon={<Inbox size={22} />}
                      title={t('digests.daily.empty.title')}
                      hint={t(
                        activeDigestFilters(filters) > 0
                          ? 'digests.daily.empty.filteredHint'
                          : 'digests.daily.empty.hint',
                      )}
                    />
                  ) : (
                    <EmptyDigest
                      icon={<FilterX size={22} />}
                      title={t('digests.daily.noPriority.title')}
                      hint={t('digests.daily.noPriority.hint', { count: data.total })}
                      action={
                        <Button onClick={() => update({ priorities: [] })}>
                          {t('digests.showAllPriorities')}
                        </Button>
                      }
                    />
                  )}
                </Panel>
              )}
            </div>

            <aside className={styles.aside} aria-label={t('digests.daily.asideLabel')}>
              <Panel index={0} tone="accent" className={styles.hero}>
                <div className={styles.heroHead}>
                  <span className={styles.heroIcon} aria-hidden="true">
                    <Mail size={16} />
                  </span>
                  <p className={styles.heroLabel}>{t('digests.daily.total')}</p>
                </div>
                <AnimatedNumber value={data.total} className={styles.heroValue} />
                <p className={styles.heroHint}>
                  {t('digests.daily.totalHint', {
                    categories: format.number(
                      data.category_counts.filter((c) => c.count > 0).length,
                    ),
                  })}
                </p>
              </Panel>
              <ExcludedPanel
                index={1}
                excluded={data.excluded}
                from={data.business_date}
                to={data.business_date}
                groupId={filters.groupId}
              />
              <CategoryCounts
                index={2}
                counts={data.category_counts}
                selected={filters.category}
                onSelect={(category) => update({ category })}
              />
            </aside>
          </div>
        </div>
      ) : digest.error ? (
        <StatusScreen
          icon={CloudOff}
          tone="danger"
          title={t('digests.daily.error')}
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
        <DigestSkeleton label={t('digests.daily.loading')} />
      )}
    </>
  );
}

function SectionPanel({ section, index }: { section: PrioritySection; index: number }) {
  const { t } = useTranslation();
  const id = `digest-${section.priority}`;
  const count = section.categories.reduce((sum, c) => sum + c.items.length, 0);
  return (
    <Panel
      index={index}
      className={styles.section}
      data-priority={section.priority}
      aria-labelledby={id}
    >
      <header className={styles.sectionHead}>
        <PriorityBadge priority={section.priority} />
        <h2 id={id} className={styles.sectionTitle}>
          {t('digests.section', { priority: t(`priorities.${section.priority}`) })}
        </h2>
        <span className={styles.sectionCount}>{t('digests.threadCount', { count })}</span>
      </header>
      {section.categories.map((category) => (
        <section key={category.category} className={styles.category}>
          <h3 className={styles.categoryHead}>
            <span>{category.name}</span>
            <span className={styles.categoryCount}>{category.items.length}</span>
          </h3>
          <DigestItemList items={category.items} when="day" />
        </section>
      ))}
    </Panel>
  );
}

interface CategoryCountsProps {
  index: number;
  counts: CategoryCount[];
  selected: string | undefined;
  onSelect: (category: string | undefined) => void;
}

/** Every category with its count; picking one scopes the digest to it. */
function CategoryCounts({ index, counts, selected, onSelect }: CategoryCountsProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const peak = Math.max(1, ...counts.map((c) => c.count));
  const active = counts.filter((c) => c.count > 0).length;
  return (
    <Panel index={index} aria-labelledby="digest-categories">
      <PanelHeader
        id="digest-categories"
        title={t('digests.categories.title')}
        subtitle={t('digests.categories.subtitle', {
          active: format.number(active),
          total: format.number(counts.length),
        })}
      />
      <ul className={styles.counts}>
        {counts.map((c) => (
          <li key={c.category}>
            <button
              type="button"
              className={styles.countRow}
              data-empty={c.count === 0 || undefined}
              aria-pressed={selected === c.category}
              onClick={() => onSelect(selected === c.category ? undefined : c.category)}
            >
              <span className={styles.countName}>{c.name}</span>
              <span className={styles.countValue}>{format.number(c.count)}</span>
              <span className={styles.countTrack} aria-hidden="true">
                <span style={{ width: `${(c.count / peak) * 100}%` }} />
              </span>
            </button>
          </li>
        ))}
      </ul>
    </Panel>
  );
}
