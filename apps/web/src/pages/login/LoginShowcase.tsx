import type { LucideIcon } from 'lucide-react';
import { Filter, Languages, MessagesSquare, Sparkles } from 'lucide-react';
import type { CSSProperties } from 'react';
import { useTranslation } from 'react-i18next';

import type { Priority } from '@/api/overview';
import { BrandMark } from '@/components/layout/Brand';

import styles from './LoginShowcase.module.css';

interface SampleItem {
  key: 'renewal' | 'activation' | 'demo';
  priority: Priority;
  /** Category names stay in English in both languages. */
  category: string;
}

const SAMPLE: SampleItem[] = [
  { key: 'renewal', priority: 'high', category: 'Quote( Extend)' },
  { key: 'activation', priority: 'medium', category: 'Tech support(Activation)' },
  { key: 'demo', priority: 'low', category: 'Demo' },
];

const FEATURES: { key: 'threads' | 'filters' | 'languages'; icon: LucideIcon }[] = [
  { key: 'threads', icon: MessagesSquare },
  { key: 'filters', icon: Filter },
  { key: 'languages', icon: Languages },
];

const delay = (step: number) => ({ '--delay': `${step * 90}ms` }) as CSSProperties;

/** The decorative half of the sign-in page: what the console does, as a sample digest. */
export function LoginShowcase() {
  const { t } = useTranslation();

  return (
    <aside className={styles.showcase} aria-label={t('login.showcase.label')}>
      <div className={styles.aurora} aria-hidden="true">
        <span className={styles.blobA} />
        <span className={styles.blobB} />
        <span className={styles.blobC} />
      </div>
      <div className={styles.grid} aria-hidden="true" />
      <div className={styles.grain} aria-hidden="true" />

      <div className={styles.content}>
        <div className={styles.brand}>
          <BrandMark size={34} />
          <span className={styles.brandName}>{t('app.name')}</span>
        </div>

        <div className={styles.copy}>
          <span className={styles.eyebrow} style={delay(0)}>
            <Sparkles size={13} aria-hidden="true" />
            {t('login.showcase.eyebrow')}
          </span>
          <h2 className={styles.headline} style={delay(1)}>
            {t('login.showcase.headline')}
          </h2>
          <p className={styles.lede} style={delay(2)}>
            {t('login.showcase.lede')}
          </p>
        </div>

        <div className={styles.stage} aria-hidden="true">
          <div className={styles.digest} style={delay(3)}>
            <div className={styles.digestHead}>
              <span className={styles.digestTitle}>{t('login.showcase.digest.title')}</span>
              <span className={styles.digestTime}>08:00</span>
            </div>
            <div className={styles.digestMeta}>{t('login.showcase.digest.meta')}</div>
            <ul className={styles.items}>
              {SAMPLE.map((item, index) => (
                <li key={item.key} className={styles.item} style={delay(5 + index)}>
                  <span className={styles.dot} data-priority={item.priority} />
                  <span className={styles.itemText}>
                    <span className={styles.customer}>
                      {t(`login.showcase.digest.items.${item.key}.customer`)}
                    </span>
                    <span className={styles.summary}>
                      {t(`login.showcase.digest.items.${item.key}.summary`)}
                    </span>
                  </span>
                  <span className={styles.category}>{item.category}</span>
                </li>
              ))}
            </ul>
          </div>

          <div className={`${styles.chip} ${styles.chipClassified}`} style={delay(8)}>
            <span className={styles.chipLabel}>{t('login.showcase.classified')}</span>
            <span className={styles.chipValue}>Quote( Extend)</span>
            <span className={styles.meter}>
              <span className={styles.meterFill} />
            </span>
            <span className={styles.chipFoot}>
              {t('login.showcase.confidence', { value: '0.92' })}
            </span>
          </div>

          <div className={`${styles.chip} ${styles.chipFiltered}`} style={delay(9)}>
            <span className={styles.chipIcon}>
              <Filter size={14} />
            </span>
            <span>
              <span className={styles.chipLabel}>{t('login.showcase.filtered.label')}</span>
              <span className={styles.chipValue}>{t('login.showcase.filtered.value')}</span>
            </span>
          </div>
        </div>

        <ul className={styles.features}>
          {FEATURES.map(({ key, icon: Icon }, index) => (
            <li key={key} style={delay(10 + index)}>
              <span className={styles.featureIcon} aria-hidden="true">
                <Icon size={15} />
              </span>
              {t(`login.showcase.features.${key}`)}
            </li>
          ))}
        </ul>
      </div>
    </aside>
  );
}
