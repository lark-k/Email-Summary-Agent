import { Tooltip } from 'antd';
import { Eraser, FileClock, PenLine, Signature } from 'lucide-react';
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';

import type { MessageDetail } from '@/api/threads';
import { useFormat } from '@/i18n/format';

import { diffBody } from './bodyDiff';
import type { BodyMode } from './bodyMode';
import styles from './ThreadDetailPage.module.css';

interface BodyViewProps {
  message: MessageDetail;
  mode: BodyMode;
}

/** The body of one message: what arrived, what cleaning kept, or both side by side. */
export function BodyView({ message, mode }: BodyViewProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const original = message.body_text;
  const cleaned = message.cleaned_body;
  const diff = useMemo(
    () => (original !== null && cleaned !== null ? diffBody(original, cleaned) : null),
    [original, cleaned],
  );

  if (original === null && cleaned === null) {
    return (
      <div className={styles.notice}>
        <FileClock size={16} aria-hidden="true" />
        {t('threadDetail.body.retained')}
      </div>
    );
  }

  const corrected = message.locked_fields.includes('cleaned_body');
  const originalPane = (
    <section className={styles.pane} aria-label={t('threadDetail.body.original')}>
      <header className={styles.paneHead}>
        <span>{t('threadDetail.body.original')}</span>
        {mode === 'compare' && diff && diff.removed > 0 && (
          <span className={styles.paneStat}>
            <Eraser size={12} aria-hidden="true" />
            {t('threadDetail.body.removed', {
              removed: format.number(diff.removed),
              total: format.number(diff.total),
            })}
          </span>
        )}
      </header>
      {original === null ? (
        <p className={styles.paneEmpty}>{t('threadDetail.body.noText')}</p>
      ) : mode === 'compare' && diff ? (
        <div className={styles.text}>
          {diff.lines.map((line, i) => (
            <div key={i} className={styles.line} data-removed={!line.kept || undefined}>
              {line.text || '\u00a0'}
            </div>
          ))}
        </div>
      ) : (
        <div className={styles.text}>{original}</div>
      )}
    </section>
  );

  const cleanedPane = (
    <section
      className={styles.pane}
      data-tone="cleaned"
      aria-label={t('threadDetail.body.cleaned')}
    >
      <header className={styles.paneHead}>
        <span>{t('threadDetail.body.cleaned')}</span>
        {corrected && (
          <Tooltip title={t('threadDetail.body.correctedHint')}>
            <span className={styles.corrected}>
              <PenLine size={12} aria-hidden="true" />
              {t('threadDetail.body.corrected')}
            </span>
          </Tooltip>
        )}
      </header>
      {cleaned === null ? (
        <p className={styles.paneEmpty}>{t('threadDetail.body.notCleaned')}</p>
      ) : cleaned.trim() === '' ? (
        <p className={styles.paneEmpty}>{t('threadDetail.body.cleanedEmpty')}</p>
      ) : (
        <div className={styles.text}>{cleaned}</div>
      )}
      {message.signature && (
        <details className={styles.signature}>
          <summary>
            <Signature size={13} aria-hidden="true" />
            {t('threadDetail.body.signature')}
          </summary>
          <div className={styles.text}>{message.signature}</div>
        </details>
      )}
    </section>
  );

  if (mode === 'original') return <div className={styles.panes}>{originalPane}</div>;
  if (mode === 'cleaned') return <div className={styles.panes}>{cleanedPane}</div>;
  return (
    <div className={styles.panes} data-mode="compare">
      {originalPane}
      {cleanedPane}
    </div>
  );
}
