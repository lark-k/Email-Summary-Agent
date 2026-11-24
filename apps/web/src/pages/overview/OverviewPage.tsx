import { Button } from 'antd';
import dayjs from 'dayjs';
import { CalendarDays, CloudOff, Globe2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import type { CustomerFilter, Priority } from '@/api/overview';
import { UNASSIGNED, useOverview } from '@/api/overview';
import { describeError } from '@/app/errorMessage';
import { customerOf, positive } from '@/app/urlParams';
import { PageHeader } from '@/components/PageHeader';
import { Panel, PanelHeader } from '@/components/Panel';
import { StatusScreen } from '@/components/StatusScreen';

import { CategoryBreakdown } from './CategoryBreakdown';
import { parseDay, todayIn } from './chart';
import { CustomerBreakdown } from './CustomerBreakdown';
import { ExcludedCard } from './ExcludedCard';
import { KpiCards } from './KpiCards';
import { OverviewFilters } from './OverviewFilters';
import styles from './OverviewPage.module.css';
import { UNREPLIED_STATUSES, threadListLink } from './threadListLink';
import { TrendChart } from './TrendChart';

/** One business day at a glance; the day and scope live in the URL, so a view can be shared. */
export function OverviewPage() {
  const { t } = useTranslation();
  const [search, setSearch] = useSearchParams();
  const date = parseDay(search.get('date'));
  const groupId = positive(search.get('group'));
  const customer = customerOf(search.get('customer'));
  const keyCustomers = search.get('key') === '1';
  const overview = useOverview({ date, groupId, customer, keyCustomers });
  const { data } = overview;
  const today = data ? todayIn(data.timezone) : undefined;

  const update = (changes: Record<string, string | undefined>) =>
    setSearch(
      (prev) => {
        const next = new URLSearchParams(prev);
        for (const [key, value] of Object.entries(changes)) {
          if (value === undefined) next.delete(key);
          else next.set(key, value);
        }
        return next;
      },
      { replace: true },
    );
  // Today is the API's default, so the address stays clean and keeps following the calendar.
  const selectDate = (day: string) => update({ date: day === today ? undefined : day });
  const selectGroup = (id: number | undefined) => update({ group: id ? String(id) : undefined });
  const selectCustomer = (next: CustomerFilter | undefined) =>
    update({ customer: next ? String(next) : undefined });
  const selectKeyCustomers = (next: boolean) => update({ key: next ? '1' : undefined });
  const threadsLink = (next: CustomerFilter) =>
    data ? threadListLink({ date: data.date, groupId, customer: next, keyCustomers }) : '/threads';
  const unrepliedLink = (next: CustomerFilter) =>
    data
      ? threadListLink({
          date: data.date,
          groupId,
          customer: next,
          statuses: UNREPLIED_STATUSES,
          keyCustomers,
        })
      : '/threads';
  const priorityLink = (priority: Priority) =>
    data
      ? threadListLink({ date: data.date, groupId, customer, priorities: [priority], keyCustomers })
      : '/threads';
  const categoryLink = (code: string) =>
    data
      ? threadListLink({ date: data.date, groupId, customer, categories: [code], keyCustomers })
      : '/threads';
  const customerName =
    customer === UNASSIGNED
      ? t('customers.unassigned')
      : (data?.customers.find((row) => row.id === customer)?.name ?? t('customers.filter.all'));

  return (
    <>
      <PageHeader
        title={t('pages.overview.title')}
        description={t('pages.overview.description')}
        extra={
          <OverviewFilters
            date={date ?? data?.date}
            today={today}
            groupId={groupId}
            customer={customer}
            keyCustomers={keyCustomers}
            onDateChange={selectDate}
            onGroupChange={selectGroup}
            onCustomerChange={selectCustomer}
            onKeyCustomersChange={selectKeyCustomers}
          />
        }
      />

      {data ? (
        <div className={styles.dashboard} data-refreshing={overview.isPlaceholderData || undefined}>
          <div className={styles.scope}>
            <span className={styles.scopeItem}>
              <CalendarDays size={14} aria-hidden="true" />
              <strong>{dayjs(data.date).format(t('overview.formats.day'))}</strong>
              <span className={styles.scopeDot} aria-hidden="true" />
              {data.group?.name ?? t('overview.filters.allGroups')}
              <span className={styles.scopeDot} aria-hidden="true" />
              {customerName}
            </span>
            <span className={styles.scopeItem} data-muted>
              <Globe2 size={14} aria-hidden="true" />
              {t('overview.timezone', { timezone: data.timezone })}
            </span>
            <span className={styles.progress} aria-hidden="true" />
          </div>

          <KpiCards data={data} priorityLink={priorityLink} />

          <div className={styles.row}>
            <Panel index={4} aria-labelledby="overview-trend">
              <PanelHeader
                id="overview-trend"
                title={t('overview.trend.title')}
                subtitle={t('overview.trend.subtitle')}
                extra={<span className={styles.hint}>{t('overview.trend.hint')}</span>}
              />
              <TrendChart points={data.trend} onSelect={selectDate} />
            </Panel>
            <ExcludedCard data={data} index={5} />
          </div>

          <CustomerBreakdown
            customers={data.customers}
            selected={customer}
            threadsLink={threadsLink}
            unrepliedLink={unrepliedLink}
            onSelect={selectCustomer}
            index={6}
          />
          <CategoryBreakdown
            categories={data.categories}
            total={data.total}
            index={7}
            categoryLink={categoryLink}
          />
        </div>
      ) : overview.error ? (
        <StatusScreen
          icon={CloudOff}
          tone="danger"
          title={t('overview.error.title')}
          description={describeError(overview.error, t)}
          actions={
            <>
              <Button
                type="primary"
                loading={overview.isFetching}
                onClick={() => void overview.refetch()}
              >
                {t('overview.error.retry')}
              </Button>
              {groupId && (
                <Button onClick={() => selectGroup(undefined)}>
                  {t('overview.error.allGroups')}
                </Button>
              )}
              {customer && (
                <Button onClick={() => selectCustomer(undefined)}>
                  {t('overview.error.allCustomers')}
                </Button>
              )}
            </>
          }
        />
      ) : (
        <OverviewSkeleton />
      )}
    </>
  );
}

function OverviewSkeleton() {
  const { t } = useTranslation();
  return (
    <div className={styles.skeleton} role="status" aria-label={t('overview.loading')}>
      <div className={styles.skeletonKpis}>
        {[0, 1, 2, 3].map((i) => (
          <span key={i} className={styles.block} />
        ))}
      </div>
      <div className={styles.row}>
        <span className={styles.block} data-size="chart" />
        <span className={styles.block} data-size="chart" />
      </div>
      <span className={styles.block} data-size="list" />
    </div>
  );
}
