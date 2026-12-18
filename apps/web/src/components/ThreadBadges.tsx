import { Tooltip } from 'antd';
import type { LucideIcon } from 'lucide-react';
import { ChevronsDown, ChevronsUp, Equal, Flag, Star, TriangleAlert } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { ThreadAssignment } from '@/api/customers';
import type { GroupInfo, Priority } from '@/api/overview';
import { UNCLASSIFIED } from '@/api/overview';
import type { LicenseInfo, ThreadStatus } from '@/api/threads';
import { useFormat } from '@/i18n/format';

import styles from './ThreadBadges.module.css';

const PRIORITY_ICONS: Record<Priority, LucideIcon> = {
  high: ChevronsUp,
  medium: Equal,
  low: ChevronsDown,
};

export function PriorityBadge({ priority }: { priority: Priority }) {
  const { t } = useTranslation();
  const Icon = PRIORITY_ICONS[priority];
  return (
    <span className={styles.priority} data-priority={priority}>
      <Icon size={13} strokeWidth={2.4} aria-hidden="true" />
      {t(`priorities.${priority}`)}
    </span>
  );
}

export function StatusBadge({ status }: { status: ThreadStatus }) {
  const { t } = useTranslation();
  return (
    <span className={styles.status} data-status={status}>
      <span className={styles.dot} aria-hidden="true" />
      {t(`statuses.${status}`)}
    </span>
  );
}

export function LicenseTag({ info, compact = false }: { info: LicenseInfo; compact?: boolean }) {
  const { t } = useTranslation();
  const intent = info.intent && info.intent !== 'unclassified' ? info.intent : null;
  const status = t(`routing.status.${info.status}`);
  const shortStatus =
    info.status === 'review' || info.status === 'failed' || info.status === 'dispatched'
      ? t(`routing.shortStatus.${info.status}`)
      : status;
  const full = ['License', intent && t(`routing.intent.${intent}`), status]
    .filter(Boolean)
    .join(' · ');
  return (
    <span
      className={styles.status}
      data-license={info.status}
      data-compact={compact || undefined}
      title={compact ? full : undefined}
    >
      <span className={styles.dot} aria-hidden="true" />
      {compact ? (
        <>
          <span className={styles.routeIntent}>
            License{intent && ` · ${t(`routing.short.${intent}`)}`}
          </span>
          <span className={styles.routeState}>· {shortStatus}</span>
        </>
      ) : (
        <span>{full}</span>
      )}
    </span>
  );
}

interface CategoryTagProps {
  code: string;
  name: string;
  /** Not classified yet, as opposed to classified as unclassified. */
  pending?: boolean;
}

/** Use the display name supplied by the surrounding view. */
export function CategoryTag({ code, name, pending }: CategoryTagProps) {
  const { t } = useTranslation();
  if (pending) {
    return (
      <span className={styles.category} data-pending>
        {t('threads.pending')}
      </span>
    );
  }
  return (
    <Tooltip title={name}>
      <span className={styles.category} data-unclassified={code === UNCLASSIFIED || undefined}>
        {name}
      </span>
    </Tooltip>
  );
}

interface CustomerTagProps {
  assignment: ThreadAssignment;
  keyCustomer?: boolean;
}

/** The assigned customer, or Unassigned; disagreeing rules also say it waits for confirmation. */
export function CustomerTag({ assignment, keyCustomer }: CustomerTagProps) {
  const { t } = useTranslation();
  if (assignment.customer) {
    return (
      <span className={styles.customer} data-key={keyCustomer || undefined}>
        {keyCustomer && (
          <Star size={12} className={styles.keyStar} aria-label={t('customers.keyCustomer')} />
        )}
        <span className={styles.customerName}>{assignment.customer.name}</span>
      </span>
    );
  }
  if (!assignment.conflict) {
    return (
      <span className={styles.customer} data-unassigned>
        {t('customers.unassigned')}
      </span>
    );
  }
  const names = assignment.candidates.map((candidate) => candidate.name).join(', ');
  return (
    <Tooltip title={t('customers.conflictHint', { names })}>
      <span className={styles.customer} data-unassigned data-conflict tabIndex={0}>
        {t('customers.unassigned')}
        <span className={styles.toConfirm}>
          <TriangleAlert size={11} aria-hidden="true" />
          {t('customers.toConfirm')}
        </span>
      </span>
    </Tooltip>
  );
}

interface ConfidenceMeterProps {
  value: number | null;
  /** Flagged for review, which tints the meter. */
  review?: boolean;
}

export function ConfidenceMeter({ value, review }: ConfidenceMeterProps) {
  const { t } = useTranslation();
  const format = useFormat();
  if (value === null) return <span className={styles.none}>–</span>;
  return (
    <span className={styles.confidence} data-review={review || undefined}>
      <span className={styles.meter} aria-hidden="true">
        <span style={{ width: `${Math.round(value * 100)}%` }} />
      </span>
      <span className="tabular">{format.percent(value)}</span>
      {review && (
        <Tooltip title={t('threads.needsReview')}>
          <Flag size={13} className={styles.flag} aria-label={t('threads.needsReview')} />
        </Tooltip>
      )}
    </span>
  );
}

interface GroupTagsProps {
  groups: Pick<GroupInfo, 'address' | 'name'>[];
  /** Groups shown before the rest collapse into a `+n`. */
  max?: number;
}

export function GroupTags({ groups, max = 2 }: GroupTagsProps) {
  const { t } = useTranslation();
  if (groups.length === 0) {
    return <span className={styles.unknownGroup}>{t('threads.unknownGroup')}</span>;
  }
  const shown = groups.slice(0, max);
  const rest = groups.slice(max);
  return (
    <span className={styles.groups}>
      {shown.map((group) => (
        <Tooltip key={group.address} title={`${group.name} · ${group.address}`}>
          <span className={styles.group}>{group.name}</span>
        </Tooltip>
      ))}
      {rest.length > 0 && (
        <Tooltip title={rest.map((g) => g.name).join(', ')}>
          <span className={styles.group} data-more>
            +{rest.length}
          </span>
        </Tooltip>
      )}
    </span>
  );
}
