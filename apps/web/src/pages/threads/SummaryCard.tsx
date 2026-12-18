import { Quote, Sparkles, Target } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { ThreadDetail } from '@/api/threads';
import { CategoryScoreChart } from '@/components/CategoryScoreChart';
import { Panel } from '@/components/Panel';
import { isSignal } from '@/i18n/codes';
import { useFormat } from '@/i18n/format';
import { useCurrentLanguage } from '@/i18n/useLanguage';

import type { AnnotationTarget } from './annotationFields';
import { AnnotateMenu } from './AnnotateTrigger';
import styles from './ThreadDetailPage.module.css';

const RING_RADIUS = 30;
const RING_LENGTH = 2 * Math.PI * RING_RADIUS;

const SUMMARY_FIELDS = ['summary_en', 'summary_zh', 'ask'] as const;

/** The model's reading of the thread: summary in the console language, ask, signals. */
export function SummaryCard({
  thread,
  onAnnotate,
}: {
  thread: ThreadDetail;
  onAnnotate?: (target: AnnotationTarget) => void;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const language = useCurrentLanguage();
  const row = thread.classification;
  const preferred = language === 'zh-CN' ? thread.summary_zh : thread.summary_en;
  const fallback = language === 'zh-CN' ? thread.summary_en : thread.summary_zh;
  const summary = preferred || fallback;
  const shownLanguage = preferred ? language : language === 'zh-CN' ? 'en' : 'zh-CN';
  const confidence = row?.confidence ?? null;
  const scores = thread.category_scores ?? [];

  return (
    <Panel index={0} tone="accent" className={styles.summaryCard} aria-labelledby="thread-summary">
      <div className={styles.summaryMain}>
        <div className={styles.summaryHead}>
          <h2 id="thread-summary" className={styles.summaryEyebrow}>
            <Sparkles size={14} aria-hidden="true" />
            {t('threadDetail.summary.title')}
            {summary && <span className={styles.langChip}>{t(`language.${shownLanguage}`)}</span>}
          </h2>
          {onAnnotate && (
            <AnnotateMenu
              fields={SUMMARY_FIELDS}
              tone="inverse"
              label={t('annotations.menuOf', { part: t('threadDetail.summary.title') })}
              onSelect={(field) => onAnnotate({ field })}
            />
          )}
        </div>
        {summary ? (
          <p className={styles.summaryText}>
            <Quote size={16} className={styles.quoteMark} aria-hidden="true" />
            {summary}
          </p>
        ) : (
          <p className={styles.summaryEmpty}>
            {thread.pending ? t('threadDetail.summary.pending') : t('threadDetail.summary.none')}
          </p>
        )}
        {row?.ask && (
          <p className={styles.ask}>
            <Target size={14} aria-hidden="true" />
            <span>
              <strong>{t('threadDetail.summary.ask')}</strong> {row.ask}
            </span>
          </p>
        )}
        {row && row.signals.length > 0 && (
          <ul className={styles.signals} aria-label={t('threadDetail.summary.signals')}>
            {row.signals.map((signal) => (
              <li key={signal}>{isSignal(signal) ? t(`signals.${signal}`) : signal}</li>
            ))}
          </ul>
        )}
      </div>
      {scores.length > 0 ? (
        <div className={styles.summaryScores}>
          <CategoryScoreChart scores={scores} inverse coordinated={thread.platform?.coordinated} />
        </div>
      ) : (
        <div
          className={styles.ring}
          role="img"
          aria-label={
            confidence === null
              ? t('threadDetail.summary.noConfidence')
              : t('threadDetail.summary.confidence', { value: format.percent(confidence) })
          }
          data-review={thread.needs_review || undefined}
        >
          <svg viewBox="0 0 72 72" aria-hidden="true">
            <circle cx="36" cy="36" r={RING_RADIUS} className={styles.ringTrack} />
            <circle
              cx="36"
              cy="36"
              r={RING_RADIUS}
              className={styles.ringValue}
              strokeDasharray={RING_LENGTH}
              strokeDashoffset={RING_LENGTH * (1 - (confidence ?? 0))}
            />
          </svg>
          <span className={styles.ringLabel}>
            <strong className="tabular">
              {confidence === null ? '–' : format.percent(confidence)}
            </strong>
            <span>
              {t(
                confidence === null
                  ? 'threadDetail.summary.noConfidence'
                  : 'threads.confidenceOnly',
              )}
            </span>
          </span>
        </div>
      )}
    </Panel>
  );
}
