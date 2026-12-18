import { useTranslation } from 'react-i18next';

import type { CategoryScore } from '@/api/threads';
import { useFormat } from '@/i18n/format';
import { useCategoryName } from '@/i18n/useCategoryName';

import styles from './CategoryScoreChart.module.css';

const MAX_SCORES = 3;

export function CategoryScoreChart({
  scores,
  inverse = false,
  coordinated = false,
}: {
  scores: readonly CategoryScore[];
  inverse?: boolean;
  coordinated?: boolean;
}) {
  const { t } = useTranslation();
  const { ratio } = useFormat();
  const categoryName = useCategoryName();
  const visible = scores.slice(0, MAX_SCORES);
  const title = coordinated ? t('routing.platformScores') : t('threads.categoryScores');

  return (
    <div
      className={styles.chart}
      data-inverse={inverse || undefined}
      role="group"
      aria-label={title}
      title={coordinated ? t('routing.scoreHint') : undefined}
    >
      {inverse && <h3 className={styles.title}>{title}</h3>}
      <ol className={styles.scores} role="list">
        {visible.map(({ code, probability }, index) => {
          const name = categoryName(code);
          return (
            <li key={code} className={styles.score} data-leading={index === 0 || undefined}>
              <span className={styles.name} title={name}>
                {name}
              </span>
              <strong className={styles.value}>{ratio(probability)}</strong>
              <span className={styles.track} aria-hidden="true">
                <span className={styles.bar} style={{ width: `${probability * 100}%` }} />
              </span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
