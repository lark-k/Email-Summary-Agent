import { Tooltip, Typography } from 'antd';
import dayjs from 'dayjs';
import { BookOpenCheck, Fingerprint, Lock } from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

import type { ThreadField } from '@/api/annotations';
import type { ClassificationDetail, ThreadDetail } from '@/api/threads';
import { Panel, PanelHeader } from '@/components/Panel';
import { CategoryTag, GroupTags, PriorityBadge, StatusBadge } from '@/components/ThreadBadges';
import { isFieldName, isReviewReason } from '@/i18n/codes';
import { useFormat } from '@/i18n/format';
import { useCategoryName } from '@/i18n/useCategoryName';

import type { AnnotationTarget } from './annotationFields';
import { AnnotateButton } from './AnnotateTrigger';
import { CustomerPanel } from './CustomerPanel';
import { DecisionReasons } from './LicensePanel';
import styles from './ThreadDetailPage.module.css';

const HASH_PREVIEW = 12;

function Row({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className={styles.fact}>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function useDate() {
  const { t } = useTranslation();
  return (value: string | null) =>
    value ? dayjs(value).format(t('threads.formats.dateTime')) : '–';
}

/** Category, review state and the other stored model fields. */
function ModelOutput({
  thread,
  index,
  onAnnotate,
}: {
  thread: ThreadDetail;
  index: number;
  onAnnotate?: (target: AnnotationTarget) => void;
}) {
  const { t } = useTranslation();
  const date = useDate();
  const row = thread.classification;
  const categoryName = useCategoryName();
  const field = (name: string) => (isFieldName(name) ? t(`fields.${name}`) : name);
  const answer = (value: boolean | null | undefined) =>
    value === null || value === undefined
      ? '–'
      : t(value ? 'threadDetail.model.yes' : 'threadDetail.model.no');
  const tools = (name: ThreadField) => (
    <>
      {row?.locked_fields.includes(name) && (
        <Tooltip title={t('threadDetail.model.lockedHint')}>
          <Lock size={12} className={styles.lock} aria-label={t('threadDetail.model.locked')} />
        </Tooltip>
      )}
      {onAnnotate && <AnnotateButton field={name} onClick={() => onAnnotate({ field: name })} />}
    </>
  );

  return (
    <Panel index={index} aria-labelledby="thread-model">
      <PanelHeader
        id="thread-model"
        title={t('threadDetail.model.title')}
        subtitle={
          row
            ? t('threadDetail.model.updated', { date: date(row.updated_at) })
            : t('threadDetail.model.pending')
        }
      />
      <dl className={styles.facts}>
        <Row label={t('threads.columns.category')}>
          <CategoryTag
            code={thread.category}
            name={categoryName(thread.category, thread.category_name)}
            pending={thread.pending}
          />
          {tools('category')}
        </Row>
        {thread.platform && (
          <>
            {thread.platform.coordinated && (
              <Row label={t('routing.categoryBasis')}>{t('workflow.license')}</Row>
            )}
            {thread.platform.original_code && (
              <Row label={t('routing.originalCategory')}>
                {categoryName(thread.platform.original_code)}
              </Row>
            )}
            <Row label={t('routing.fit')}>{thread.platform.fit.toFixed(4)}</Row>
            <Row label={t('routing.model')}>
              <Tooltip title={thread.platform.model}>
                <span>
                  {thread.platform.provider === 'f94'
                    ? t('workflow.ensemble')
                    : `${thread.platform.provider} · ${thread.platform.model.slice(0, 12)}`}
                </span>
              </Tooltip>
            </Row>
          </>
        )}
        <Row label={t('threads.columns.priority')}>
          <PriorityBadge priority={thread.priority} />
          {tools('priority')}
        </Row>
        <Row label={t('threads.columns.status')}>
          <StatusBadge status={thread.status} />
        </Row>
        {(row || onAnnotate) && (
          <>
            <Row label={t('fields.needs_reply')}>
              {answer(row ? row.signals.includes('awaiting_reply') : null)}
              {tools('needs_reply')}
            </Row>
            <Row label={t('threadDetail.model.customer')}>
              {row?.customer ?? '–'}
              {tools('customer')}
            </Row>
            <Row label={t('threadDetail.model.marketing')}>
              {answer(row?.is_marketing)}
              {tools('is_marketing')}
            </Row>
          </>
        )}
        {row && <Row label={t('threadDetail.model.source')}>{t(`sources.${row.source}`)}</Row>}
      </dl>
      {/* Original platform evidence can outlive the actionable category review. */}
      {thread.platform &&
        row?.review_reasons.includes('low_confidence') &&
        !row.locked_fields.includes('category') && (
          <DecisionReasons reasons={thread.platform.reasons} />
        )}
      {row && row.review_reasons.some((r) => r !== 'low_confidence' || !thread.platform) && (
        <div className={styles.review}>
          <strong>{t('threads.needsReview')}</strong>
          <ul>
            {row.review_reasons
              .filter((r) => r !== 'low_confidence' || !thread.platform)
              .map((reason) => (
                <li key={reason}>
                  {isReviewReason(reason) ? t(`reviewReasons.${reason}`) : reason}
                </li>
              ))}
          </ul>
        </div>
      )}
      {row && row.locked_fields.length > 0 && (
        <p className={styles.lockedNote}>
          <Lock size={12} aria-hidden="true" />
          {t('threadDetail.model.lockedFields', {
            fields: row.locked_fields.map(field).join(t('threadDetail.listSeparator')),
          })}
        </p>
      )}
    </Panel>
  );
}

/** The immutable configuration snapshot that produced the result. */
function Configuration({ row, index }: { row: ClassificationDetail | null; index: number }) {
  const { t } = useTranslation();
  const hash = row?.effective_config_hash;
  return (
    <Panel index={index} aria-labelledby="thread-config">
      <PanelHeader
        id="thread-config"
        title={t('threadDetail.config.title')}
        subtitle={t('threadDetail.config.subtitle')}
      />
      {hash ? (
        <div className={styles.hash}>
          <Fingerprint size={16} aria-hidden="true" />
          <Typography.Text
            className={styles.mono}
            copyable={{ text: hash, tooltips: [t('threadDetail.copy'), t('threadDetail.copied')] }}
          >
            <Tooltip title={hash}>
              <span>{hash.slice(0, HASH_PREVIEW)}…</span>
            </Tooltip>
          </Typography.Text>
          {row?.effective_config_id && (
            <span className={styles.configId}>
              {t('threadDetail.config.id', { id: row.effective_config_id })}
            </span>
          )}
        </div>
      ) : (
        <p className={styles.placeholder}>
          {row ? t('threadDetail.config.legacy') : t('threadDetail.config.pending')}
        </p>
      )}
    </Panel>
  );
}

/** The labelled examples the prompt was shown, with their retrieval scores. */
function Examples({ row, index }: { row: ClassificationDetail | null; index: number }) {
  const { t } = useTranslation();
  const format = useFormat();
  const examples = row?.examples_used ?? [];
  return (
    <Panel index={index} aria-labelledby="thread-examples">
      <PanelHeader
        id="thread-examples"
        title={t('threadDetail.examples.title')}
        subtitle={t('threadDetail.examples.subtitle')}
      />
      {examples.length === 0 ? (
        <div className={styles.examplesEmpty}>
          <BookOpenCheck size={18} aria-hidden="true" />
          <p>{t('threadDetail.examples.empty')}</p>
        </div>
      ) : (
        <ol className={styles.examples}>
          {examples.map((example, i) => {
            const about = [example.category_name ?? example.category, example.subject]
              .filter((part) => typeof part === 'string' && part.length > 0)
              .join(' · ');
            return (
              <li key={example.example_id ?? i}>
                <span className={styles.exampleId}>
                  {example.example_id !== undefined
                    ? t('threadDetail.examples.id', { id: example.example_id })
                    : t('threadDetail.examples.unnamed')}
                </span>
                <span className={styles.exampleMeta}>
                  {[
                    example.method,
                    example.example_set_version_id !== undefined &&
                      t('threadDetail.examples.version', { id: example.example_set_version_id }),
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </span>
                {about && (
                  <span className={styles.exampleSubject} title={about}>
                    {about}
                  </span>
                )}
                {typeof example.score === 'number' && (
                  <span className={styles.score}>
                    <span className={styles.scoreBar} aria-hidden="true">
                      <span
                        style={{ width: `${Math.min(1, Math.max(0, example.score)) * 100}%` }}
                      />
                    </span>
                    <span className="tabular">
                      {format.number(Math.round(example.score * 100) / 100)}
                    </span>
                  </span>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </Panel>
  );
}

/** Where the thread came from and when things happened. */
function Facts({ thread, index }: { thread: ThreadDetail; index: number }) {
  const { t } = useTranslation();
  const date = useDate();
  return (
    <Panel index={index} aria-labelledby="thread-facts">
      <PanelHeader id="thread-facts" title={t('threadDetail.facts.title')} />
      <dl className={styles.facts}>
        <Row label={t('threads.columns.groups')}>
          <GroupTags groups={thread.groups} max={4} />
        </Row>
        <Row label={t('threadDetail.facts.first')}>{date(thread.first_message_at)}</Row>
        <Row label={t('threadDetail.facts.lastCustomer')}>
          {date(thread.last_customer_message_at)}
        </Row>
        <Row label={t('threadDetail.facts.last')}>{date(thread.last_message_at)}</Row>
        {thread.claimed_at && (
          <Row label={t('threadDetail.facts.claimed')}>{date(thread.claimed_at)}</Row>
        )}
      </dl>
    </Panel>
  );
}

export function DetailSidebar({
  thread,
  onAnnotate,
}: {
  thread: ThreadDetail;
  onAnnotate?: (target: AnnotationTarget) => void;
}) {
  return (
    <aside className={styles.sidebar}>
      <ModelOutput thread={thread} index={2} onAnnotate={onAnnotate} />
      <CustomerPanel thread={thread} index={3} />
      <Configuration row={thread.classification} index={4} />
      <Examples row={thread.classification} index={5} />
      <Facts thread={thread} index={6} />
    </aside>
  );
}
