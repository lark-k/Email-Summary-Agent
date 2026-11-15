import type { ReactNode } from 'react';

import styles from './StatusTag.module.css';

export type StatusTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger';

interface StatusTagProps {
  tone: StatusTone;
  /** A pulsing dot for something still going on. */
  live?: boolean;
  children: ReactNode;
}

/** A state as a coloured dot and its label, e.g. of a digest, a delivery or a job run. */
export function StatusTag({ tone, live, children }: StatusTagProps) {
  return (
    <span className={styles.tag} data-tone={tone}>
      <span className={styles.dot} data-live={live || undefined} aria-hidden="true" />
      {children}
    </span>
  );
}
