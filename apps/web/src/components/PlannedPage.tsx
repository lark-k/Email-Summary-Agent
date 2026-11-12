import { CircleCheck, Sparkles } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { PageHeader } from './PageHeader';
import styles from './PlannedPage.module.css';

export type PlannedPageKey =
  | 'overview'
  | 'threads'
  | 'threadDetail'
  | 'review'
  | 'dailyDigest'
  | 'weeklyDigest'
  | 'deliveries'
  | 'excluded'
  | 'jobs'
  | 'settings';

type PreviewKind = 'dashboard' | 'table' | 'detail' | 'document' | 'form';

const PREVIEWS: Record<PlannedPageKey, PreviewKind> = {
  overview: 'dashboard',
  threads: 'table',
  threadDetail: 'detail',
  review: 'table',
  dailyDigest: 'document',
  weeklyDigest: 'document',
  deliveries: 'table',
  excluded: 'table',
  jobs: 'table',
  settings: 'form',
};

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
          <Preview kind={PREVIEWS[page]} />
        </section>
      </div>
    </>
  );
}

function Bar({ w, h = 10, tone }: { w: string; h?: number; tone?: 'soft' | 'accent' }) {
  return <span className={styles.bar} data-tone={tone} style={{ width: w, height: h }} />;
}

function Preview({ kind }: { kind: PreviewKind }) {
  if (kind === 'dashboard') {
    return (
      <div className={styles.preview} aria-hidden="true">
        <div className={styles.kpis}>
          {['62%', '48%', '70%', '55%'].map((w, i) => (
            <div key={i} className={styles.tile}>
              <Bar w="45%" h={8} tone="soft" />
              <Bar w={w} h={18} />
            </div>
          ))}
        </div>
        <div className={styles.chart}>
          <svg viewBox="0 0 400 120" preserveAspectRatio="none" className={styles.chartSvg}>
            <defs>
              <linearGradient id="planned-area" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0" stopColor="#6366F1" stopOpacity="0.22" />
                <stop offset="1" stopColor="#6366F1" stopOpacity="0" />
              </linearGradient>
            </defs>
            <path
              d="M0 92 L31 80 L62 86 L92 64 L123 70 L154 52 L185 60 L215 40 L246 48 L277 34 L308 44 L338 26 L369 32 L400 18 L400 120 L0 120 Z"
              fill="url(#planned-area)"
            />
            <path
              d="M0 92 L31 80 L62 86 L92 64 L123 70 L154 52 L185 60 L215 40 L246 48 L277 34 L308 44 L338 26 L369 32 L400 18"
              fill="none"
              stroke="#6366F1"
              strokeOpacity="0.55"
              strokeWidth="2"
              vectorEffect="non-scaling-stroke"
            />
          </svg>
        </div>
      </div>
    );
  }
  if (kind === 'table') {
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
  if (kind === 'detail') {
    return (
      <div className={styles.preview} aria-hidden="true">
        <div className={styles.split}>
          <div className={styles.pane}>
            <Bar w="40%" h={9} tone="soft" />
            <Bar w="92%" />
            <Bar w="84%" />
            <Bar w="88%" />
            <Bar w="60%" />
          </div>
          <div className={styles.pane}>
            <Bar w="40%" h={9} tone="soft" />
            <Bar w="76%" />
            <Bar w="68%" />
            <Bar w="52%" />
          </div>
        </div>
        <div className={styles.pane}>
          <Bar w="28%" h={9} tone="soft" />
          <div className={styles.filters}>
            <Bar w="14%" h={20} tone="accent" />
            <Bar w="10%" h={20} tone="soft" />
            <Bar w="18%" h={20} tone="soft" />
          </div>
        </div>
      </div>
    );
  }
  if (kind === 'document') {
    return (
      <div className={styles.preview} aria-hidden="true">
        {['High', 'Medium'].map((section) => (
          <div key={section} className={styles.pane}>
            <div className={styles.filters}>
              <Bar w="10%" h={18} tone="accent" />
              <Bar w="24%" h={10} />
            </div>
            <Bar w="90%" tone="soft" />
            <Bar w="78%" tone="soft" />
            <Bar w="84%" tone="soft" />
          </div>
        ))}
      </div>
    );
  }
  return (
    <div className={styles.preview} aria-hidden="true">
      {[0, 1, 2].map((field) => (
        <div key={field} className={styles.field}>
          <Bar w="26%" h={9} tone="soft" />
          <Bar w="100%" h={30} tone="soft" />
        </div>
      ))}
      <div className={styles.filters}>
        <span className={styles.spacer} />
        <Bar w="14%" h={30} tone="soft" />
        <Bar w="16%" h={30} tone="accent" />
      </div>
    </div>
  );
}
