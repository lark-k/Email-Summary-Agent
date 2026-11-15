import { CircleCheck, Sparkles } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { PageHeader } from './PageHeader';
import styles from './PlannedPage.module.css';

export type PlannedPageKey = 'review';

/** A page whose content is built in a later step: what it will show and a layout preview. */
export function PlannedPage({ page }: { page: PlannedPageKey }) {
  const { t } = useTranslation();
  const features = t(`pages.${page}.features`, { returnObjects: true });

  return (
    <>
      <PageHeader
        title={t(`pages.${page}.title`)}
        description={t(`pages.${page}.description`)}
        extra={
          <span className={styles.badge}>
            <Sparkles size={13} aria-hidden="true" />
            {t('planned.badge')}
          </span>
        }
      />
      <div className={styles.grid}>
        <section className={styles.card} aria-labelledby={`${page}-planned`}>
          <h2 id={`${page}-planned`} className={styles.heading}>
            {t('planned.heading')}
          </h2>
          <ul className={styles.features}>
            {features.map((feature) => (
              <li key={feature}>
                <CircleCheck size={17} className={styles.check} aria-hidden="true" />
                <span>{feature}</span>
              </li>
            ))}
          </ul>
          <p className={styles.note}>{t('planned.note')}</p>
        </section>
        <section
          className={`${styles.card} ${styles.previewCard}`}
          aria-label={t('planned.preview')}
        >
          <span className={styles.previewLabel}>{t('planned.preview')}</span>
          <TablePreview />
        </section>
      </div>
    </>
  );
}

function Bar({ w, h = 10, tone }: { w: string; h?: number; tone?: 'soft' | 'accent' }) {
  return <span className={styles.bar} data-tone={tone} style={{ width: w, height: h }} />;
}

function TablePreview() {
  return (
    <div className={styles.preview} aria-hidden="true">
      <div className={styles.filters}>
        <Bar w="22%" h={26} tone="soft" />
        <Bar w="16%" h={26} tone="soft" />
        <Bar w="16%" h={26} tone="soft" />
        <span className={styles.spacer} />
        <Bar w="12%" h={26} tone="accent" />
      </div>
      <div className={styles.table}>
        {[0, 1, 2, 3, 4, 5].map((row) => (
          <div key={row} className={styles.row} data-head={row === 0 || undefined}>
            <Bar w="34%" h={row === 0 ? 8 : 10} tone={row === 0 ? 'soft' : undefined} />
            <Bar w="14%" h={row === 0 ? 8 : 10} tone="soft" />
            <Bar w="12%" h={row === 0 ? 8 : 16} tone={row === 0 ? 'soft' : 'accent'} />
            <Bar w="18%" h={row === 0 ? 8 : 10} tone="soft" />
          </div>
        ))}
      </div>
    </div>
  );
}
