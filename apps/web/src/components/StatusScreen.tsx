import type { LucideIcon } from 'lucide-react';
import type { ReactNode } from 'react';

import styles from './StatusScreen.module.css';

interface StatusScreenProps {
  icon: LucideIcon;
  tone?: 'neutral' | 'danger';
  title: ReactNode;
  description: ReactNode;
  actions?: ReactNode;
  children?: ReactNode;
}

/** A centred message for not-found and error states. */
export function StatusScreen({
  icon: Icon,
  tone = 'neutral',
  title,
  description,
  actions,
  children,
}: StatusScreenProps) {
  return (
    <div className={styles.screen}>
      <div className={styles.panel}>
        <span className={styles.icon} data-tone={tone} aria-hidden="true">
          <Icon size={22} strokeWidth={1.8} />
        </span>
        <h1 className={styles.title}>{title}</h1>
        <p className={styles.description}>{description}</p>
        {children}
        {actions && <div className={styles.actions}>{actions}</div>}
      </div>
    </div>
  );
}
