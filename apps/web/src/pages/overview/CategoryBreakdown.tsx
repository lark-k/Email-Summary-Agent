import type { CSSProperties } from 'react';
import { useTranslation } from 'react-i18next';

import type { CategoryCount } from '@/api/overview';
import { UNCLASSIFIED } from '@/api/overview';
import { Panel, PanelHeader } from '@/components/Panel';
import { useFormat } from '@/i18n/format';

import styles from './CategoryBreakdown.module.css';

interface CategoryBreakdownProps {
  categories: CategoryCount[];
  total: number;
  index: number;
}

/** Threads per category, busiest first; categories without threads stay listed, dimmed. */
export function CategoryBreakdown({ categories, total, index }: CategoryBreakdownProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const ranked = categories
    .map((category, order) => ({ ...category, order }))
    .sort((a, b) => b.count - a.count || a.order - b.order);
  const peak = Math.max(1, ...categories.map((c) => c.count));
  const active = categories.filter((c) => c.count > 0).length;

  return (
    <Panel index={index} aria-labelledby="overview-categories">
      <PanelHeader
        id="overview-categories"
        title={t('overview.categories.title')}
        subtitle={t('overview.categories.subtitle', {
          active: format.number(active),
          total: format.number(categories.length),
        })}
      />
      <ol
        className={styles.list}
        style={{ '--rows': Math.ceil(ranked.length / 2) } as CSSProperties}
      >
        {ranked.map((category, i) => (
          <li
            key={category.category}
            className={styles.row}
            data-empty={category.count === 0 || undefined}
            data-unclassified={category.category === UNCLASSIFIED || undefined}
            style={{ '--i': i } as CSSProperties}
          >
            <span className={styles.rank} aria-hidden="true">
              {String(i + 1).padStart(2, '0')}
            </span>
            <span className={styles.body}>
              <span className={styles.head}>
                <span className={styles.name}>{category.name}</span>
                <span className={styles.figures}>
                  <span className={styles.count}>{format.number(category.count)}</span>
                  <span className={styles.share}>
                    {total > 0 ? format.percent(category.count / total) : '–'}
                  </span>
                </span>
              </span>
              <span className={styles.track} aria-hidden="true">
                <span style={{ width: `${(category.count / peak) * 100}%` }} />
              </span>
            </span>
          </li>
        ))}
      </ol>
    </Panel>
  );
}
