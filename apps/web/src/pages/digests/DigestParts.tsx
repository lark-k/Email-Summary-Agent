import { ArrowUpRight, BellOff, CalendarDays, Globe2, Info, Megaphone } from 'lucide-react';
import type { TFunction } from 'i18next';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { DigestScope, ExcludedCounts } from '@/api/digests';
import type { Priority } from '@/api/overview';
import { Panel, PanelHeader } from '@/components/Panel';
import { useFormat } from '@/i18n/format';
import { excludedLink } from '@/pages/excluded/excludedState';

import styles from './DigestPage.module.css';

interface ScopeBarProps {
  period: string;
  scope: DigestScope;
  /** The name of the category in scope, if one is. */
  categoryName: string | undefined;
  timezone: string;
}

/** What the digest on screen covers; a sweeping line shows while another loads. */
export function ScopeBar({ period, scope, categoryName, timezone }: ScopeBarProps) {
  const { t } = useTranslation();
  return (
    <div className={styles.scope}>
      <span className={styles.scopeItem}>
        <CalendarDays size={14} aria-hidden="true" />
        <strong>{period}</strong>
        <span className={styles.scopeDot} aria-hidden="true" />
        {scope.group?.name ?? t('overview.filters.allGroups')}
        <span className={styles.scopeDot} aria-hidden="true" />
        {scopeCustomer(scope, t)}
        <span className={styles.scopeDot} aria-hidden="true" />
        {categoryName ?? t('digests.filters.allCategories')}
      </span>
      <span className={styles.scopeItem} data-muted>
        <Globe2 size={14} aria-hidden="true" />
        {t('overview.timezone', { timezone })}
      </span>
      <span className={styles.progress} aria-hidden="true" />
    </div>
  );
}

function scopeCustomer(scope: Pick<DigestScope, 'customer' | 'unassigned'>, t: TFunction): string {
  if (scope.unassigned) return t('customers.unassigned');
  return scope.customer?.name ?? t('customers.filter.all');
}

/** Says what the priority filter leaves out, since the counts beside it do not follow it. */
export function PriorityNote({
  priorities,
  children,
}: {
  priorities: Priority[];
  children: string;
}) {
  const { t } = useTranslation();
  if (priorities.length === 0) return null;
  const names = priorities.map((p) => t(`priorities.${p}`)).join(t('digests.listSeparator'));
  return (
    <p className={styles.note} role="note">
      <Info size={14} aria-hidden="true" />
      <span>
        {t('digests.priorityNote', { priorities: names })} {children}
      </span>
    </p>
  );
}

interface ExcludedPanelProps {
  index: number;
  excluded: ExcludedCounts;
  /** The days the digest covers, which the links carry over. */
  from: string;
  to: string;
  groupId: number | undefined;
}

/** Mail kept out of the digest, each kind opening the excluded list for the same days. */
export function ExcludedPanel({ index, excluded, from, to, groupId }: ExcludedPanelProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const rows = [
    { kind: 'marketing', key: 'marketing', icon: Megaphone, count: excluded.marketing },
    {
      kind: 'system_notification',
      key: 'system',
      icon: BellOff,
      count: excluded.system_notifications,
    },
  ] as const;

  return (
    <Panel index={index} aria-labelledby="digest-excluded">
      <PanelHeader
        id="digest-excluded"
        title={t('digests.excluded.title')}
        subtitle={t('digests.excluded.subtitle')}
      />
      <ul className={styles.excluded}>
        {rows.map(({ kind, key, icon: Icon, count }) => (
          <li key={kind}>
            <Link
              to={excludedLink(kind, from, to, groupId)}
              className={styles.excludedRow}
              data-kind={key}
            >
              <span className={styles.excludedIcon} aria-hidden="true">
                <Icon size={15} />
              </span>
              <span className={styles.excludedLabel}>{t(`digests.excluded.${key}`)}</span>
              <span className={styles.excludedCount}>{format.number(count)}</span>
              <ArrowUpRight size={14} className={styles.excludedArrow} aria-hidden="true" />
            </Link>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

interface EmptyDigestProps {
  icon: ReactNode;
  title: string;
  hint: string;
  action?: ReactNode;
}

export function EmptyDigest({ icon, title, hint, action }: EmptyDigestProps) {
  return (
    <div className={styles.empty}>
      <span className={styles.emptyIcon} aria-hidden="true">
        {icon}
      </span>
      <strong>{title}</strong>
      <p>{hint}</p>
      {action}
    </div>
  );
}

export function DigestSkeleton({ label }: { label: string }) {
  return (
    <div className={styles.skeleton} role="status" aria-label={label}>
      <div className={styles.layout}>
        <div className={styles.main}>
          <span className={styles.block} data-size="tall" />
          <span className={styles.block} />
        </div>
        <div className={styles.aside}>
          <span className={styles.block} data-size="short" />
          <span className={styles.block} />
        </div>
      </div>
    </div>
  );
}
