import type { CSSProperties, HTMLAttributes, PointerEvent, ReactNode } from 'react';

import styles from './Panel.module.css';

interface PanelProps extends HTMLAttributes<HTMLElement> {
  /** Position in the page, which staggers the entrance. */
  index: number;
  /** `accent` is the brand-coloured card that leads the page. */
  tone?: 'default' | 'accent';
}

/** A card of a console page; a soft light follows the pointer across it. */
export function Panel({ index, tone, className, style, children, ...rest }: PanelProps) {
  const follow = (event: PointerEvent<HTMLElement>) => {
    const target = event.currentTarget;
    const rect = target.getBoundingClientRect();
    target.style.setProperty('--spot-x', `${event.clientX - rect.left}px`);
    target.style.setProperty('--spot-y', `${event.clientY - rect.top}px`);
  };
  return (
    <section
      className={className ? `${styles.panel} ${className}` : styles.panel}
      style={{ ...style, '--i': index } as CSSProperties}
      data-tone={tone === 'accent' ? tone : undefined}
      onPointerMove={follow}
      {...rest}
    >
      {children}
    </section>
  );
}

interface PanelHeaderProps {
  id: string;
  title: ReactNode;
  subtitle?: ReactNode;
  extra?: ReactNode;
}

export function PanelHeader({ id, title, subtitle, extra }: PanelHeaderProps) {
  return (
    <header className={styles.header}>
      <div className={styles.headerText}>
        <h2 id={id} className={styles.title}>
          {title}
        </h2>
        {subtitle && <p className={styles.subtitle}>{subtitle}</p>}
      </div>
      {extra}
    </header>
  );
}
