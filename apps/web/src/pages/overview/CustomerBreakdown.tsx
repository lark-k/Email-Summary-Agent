import { Button } from 'antd';
import { ArrowUpRight } from 'lucide-react';
import type { CSSProperties } from 'react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { useCustomers } from '@/api/customers';
import type { CustomerFilter, CustomerOverview } from '@/api/overview';
import { UNASSIGNED } from '@/api/overview';
import { Panel, PanelHeader } from '@/components/Panel';
import { CustomerTag } from '@/components/ThreadBadges';
import { useFormat } from '@/i18n/format';

import styles from './CustomerBreakdown.module.css';

/** Rows listed before the rest are folded away. */
const FOLDED = 8;

const filterOf = (row: CustomerOverview): CustomerFilter => row.id ?? UNASSIGNED;

interface CustomerBreakdownProps {
  customers: CustomerOverview[];
  selected: CustomerFilter | undefined;
  /** The thread list of one customer, with the rest of the overview's scope. */
  threadsLink: (customer: CustomerFilter) => string;
  /** That same list limited to threads the overview still counts as unreplied. */
  unrepliedLink: (customer: CustomerFilter) => string;
  onSelect: (customer: CustomerFilter | undefined) => void;
  index: number;
}

/** Threads per customer on the day, busiest first, with each customer's 14 days. */
export function CustomerBreakdown({
  customers,
  selected,
  threadsLink,
  unrepliedLink,
  onSelect,
  index,
}: CustomerBreakdownProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const directory = useCustomers();
  const [expanded, setExpanded] = useState(false);
  const keyIds = new Set(directory.data?.filter((c) => c.key_customer).map((c) => c.id));

  const ranked = customers
    .map((row, order) => ({ row, order, fortnight: row.trend.reduce((n, p) => n + p.total, 0) }))
    .sort(
      (a, b) =>
        Number(a.row.id === null) - Number(b.row.id === null) ||
        b.row.threads - a.row.threads ||
        b.fortnight - a.fortnight ||
        a.order - b.order,
    );
  const shown = expanded ? ranked : ranked.slice(0, FOLDED);
  const nameOf = (row: CustomerOverview) => row.name ?? t('customers.unassigned');

  return (
    <Panel index={index} aria-labelledby="overview-customers">
      <PanelHeader
        id="overview-customers"
        title={t('overview.customers.title')}
        subtitle={t('overview.customers.subtitle')}
        extra={
          ranked.length > 0 && (
            <span className={styles.hint}>
              {t(selected ? 'overview.customers.hintSelected' : 'overview.customers.hint')}
            </span>
          )
        }
      />
      {ranked.length > 0 ? (
        <table className={styles.table}>
          <thead>
            <tr>
              <th scope="col">{t('overview.customers.customer')}</th>
              <th scope="col" className={styles.number}>
                {t('overview.customers.threads')}
              </th>
              <th scope="col" className={styles.number}>
                {t('overview.customers.unreplied')}
              </th>
              <th scope="col">{t('overview.customers.trend')}</th>
              <th scope="col" className={styles.action} aria-label={t('overview.customers.open')} />
            </tr>
          </thead>
          <tbody>
            {shown.map(({ row, fortnight }, i) => {
              const filter = filterOf(row);
              const active = selected === filter;
              const name = nameOf(row);
              return (
                <tr
                  key={row.id ?? UNASSIGNED}
                  data-selected={active || undefined}
                  style={{ '--i': i } as CSSProperties}
                >
                  <th scope="row">
                    <button
                      type="button"
                      className={styles.pick}
                      aria-pressed={active}
                      onClick={() => onSelect(active ? undefined : filter)}
                    >
                      <CustomerTag
                        assignment={{
                          customer: row.id === null ? null : { id: row.id, name },
                          source: null,
                          conflict: false,
                          candidates: [],
                        }}
                        keyCustomer={row.id !== null && keyIds.has(row.id)}
                      />
                    </button>
                  </th>
                  <td className={styles.number} data-empty={row.threads === 0 || undefined}>
                    {format.number(row.threads)}
                  </td>
                  <td className={styles.number} data-alert={row.unreplied > 0 || undefined}>
                    <Link
                      to={unrepliedLink(filter)}
                      className={styles.numberLink}
                      aria-label={t('overview.customers.openUnreplied', { name })}
                    >
                      {format.number(row.unreplied)}
                    </Link>
                  </td>
                  <td>
                    <span className={styles.trend}>
                      <Sparkline
                        trend={row.trend}
                        label={t('overview.customers.trendLabel', {
                          name,
                          count: fortnight,
                          total: format.number(fortnight),
                        })}
                      />
                      <span className={styles.fortnight}>{format.number(fortnight)}</span>
                    </span>
                  </td>
                  <td className={styles.action}>
                    <Link
                      to={threadsLink(filter)}
                      className={styles.open}
                      aria-label={t('overview.customers.openOne', { name })}
                    >
                      <ArrowUpRight size={15} aria-hidden="true" />
                    </Link>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : (
        <p className={styles.empty}>{t('overview.customers.empty')}</p>
      )}
      {ranked.length > FOLDED && (
        <Button type="link" className={styles.more} onClick={() => setExpanded((v) => !v)}>
          {expanded
            ? t('overview.customers.less')
            : t('overview.customers.more', { count: ranked.length })}
        </Button>
      )}
    </Panel>
  );
}

/** One bar per day, scaled to the customer's own busiest day; the last bar is the day shown. */
function Sparkline({ trend, label }: { trend: CustomerOverview['trend']; label: string }) {
  const peak = Math.max(1, ...trend.map((p) => p.total));
  const last = trend.length - 1;
  return (
    <span className={styles.spark} role="img" aria-label={label}>
      {trend.map((point, i) => (
        <span
          key={point.date}
          data-last={i === last || undefined}
          data-zero={point.total === 0 || undefined}
          style={{ height: `${(point.total / peak) * 100}%` }}
        />
      ))}
    </span>
  );
}
