import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import styles from './Brand.module.css';

export function BrandMark({ size = 32 }: { size?: number }) {
  const gradient = useId();
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" aria-hidden="true">
      <defs>
        <linearGradient id={gradient} x1="4" y1="2" x2="28" y2="30" gradientUnits="userSpaceOnUse">
          <stop stopColor="#6366F1" />
          <stop offset="1" stopColor="#4338CA" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="9" fill={`url(#${gradient})`} />
      <rect x="7.5" y="10" width="17" height="13" rx="3" stroke="#fff" strokeWidth="2" />
      <path
        d="m8.5 12 7.5 5.5 7.5-5.5"
        stroke="#fff"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="24" cy="9.5" r="3.4" fill="#FBBF24" stroke="#4F46E5" strokeWidth="1.6" />
    </svg>
  );
}

export function Brand({ compact = false }: { compact?: boolean }) {
  const { t } = useTranslation();
  return (
    <div className={styles.brand} data-compact={compact || undefined}>
      <BrandMark />
      {!compact && (
        <div className={styles.text}>
          <span className={styles.name}>{t('app.name')}</span>
          <span className={styles.tagline}>{t('app.tagline')}</span>
        </div>
      )}
    </div>
  );
}
