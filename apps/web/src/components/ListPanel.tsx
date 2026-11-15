import { Button, Tooltip } from 'antd';
import type { LucideIcon } from 'lucide-react';
import { RotateCw, X } from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

import { AnimatedNumber } from './AnimatedNumber';
import styles from './ListPanel.module.css';
import { Panel } from './Panel';

interface ListPanelProps {
  /** The id of the heading, which names the panel. */
  id: string;
  index?: number;
  children: ReactNode;
}

/** The card of a list page: a heading, filters and a table that runs to the edges. */
export function ListPanel({ id, index = 0, children }: ListPanelProps) {
  return (
    <Panel index={index} className={styles.panel} aria-labelledby={id}>
      {children}
    </Panel>
  );
}

interface ListHeadProps {
  id: string;
  /** Unknown until the first answer. */
  total: number | undefined;
  /** The noun after the count, already pluralized. */
  unit: string;
  /** Shown before the first answer. */
  title: string;
  hint?: ReactNode;
  fetching: boolean;
  onRefresh: () => void;
  /** More controls before the refresh button. */
  extra?: ReactNode;
}

export function ListHead({
  id,
  total,
  unit,
  title,
  hint,
  fetching,
  onRefresh,
  extra,
}: ListHeadProps) {
  const { t } = useTranslation();
  return (
    <header className={styles.head}>
      <div className={styles.headText}>
        <h2 id={id} className={styles.heading}>
          {total === undefined ? (
            title
          ) : (
            <>
              <AnimatedNumber value={total} className={styles.total} />
              <span>{unit}</span>
            </>
          )}
        </h2>
        {hint && <p className={styles.hint}>{hint}</p>}
      </div>
      <div className={styles.headActions}>
        {extra}
        <Tooltip title={t('list.refresh')}>
          <Button
            type="text"
            className={styles.refresh}
            icon={<RotateCw size={16} data-spinning={fetching || undefined} />}
            aria-label={t('list.refresh')}
            onClick={onRefresh}
          />
        </Tooltip>
      </div>
    </header>
  );
}

interface ListFiltersProps {
  label: string;
  /** How many filters narrow the list; a clear button appears when any do. */
  active: number;
  onClear: () => void;
  children: ReactNode;
}

export function ListFilters({ label, active, onClear, children }: ListFiltersProps) {
  const { t } = useTranslation();
  return (
    <div className={styles.filters} role="search" aria-label={label}>
      {children}
      {active > 0 && (
        <Button type="text" className={styles.clear} icon={<X size={14} />} onClick={onClear}>
          {t('list.clear', { count: active })}
        </Button>
      )}
    </div>
  );
}

interface ListEmptyProps {
  icon: LucideIcon;
  title: string;
  hint: string;
  action?: ReactNode;
}

/** In place of table rows when there are none. */
export function ListEmpty({ icon: Icon, title, hint, action }: ListEmptyProps) {
  return (
    <div className={styles.empty}>
      <span className={styles.emptyIcon} aria-hidden="true">
        <Icon size={22} />
      </span>
      <strong>{title}</strong>
      <p>{hint}</p>
      {action}
    </div>
  );
}
