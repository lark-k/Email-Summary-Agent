import { Button, Typography } from 'antd';
import dayjs from 'dayjs';
import { Ban, ChevronDown, Forward, Lock, Paperclip } from 'lucide-react';
import type { CSSProperties } from 'react';
import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import { MESSAGE_FIELDS } from '@/api/annotations';
import type { MessageDetail } from '@/api/threads';
import { GroupTags } from '@/components/ThreadBadges';
import { isFieldName, isFilterRule } from '@/i18n/codes';

import type { AnnotationTarget } from './annotationFields';
import { AnnotateMenu } from './AnnotateTrigger';
import type { BodyMode } from './bodyMode';
import { BodyView } from './BodyView';
import { hueOf, initials } from './text';
import styles from './ThreadDetailPage.module.css';

interface MessageCardProps {
  message: MessageDetail;
  mode: BodyMode;
  expanded: boolean;
  onToggle: () => void;
  onAnnotate?: (target: AnnotationTarget) => void;
  onForward: () => void;
}

export function MessageCard({
  message,
  mode,
  expanded,
  onToggle,
  onAnnotate,
  onForward,
}: MessageCardProps) {
  const { t } = useTranslation();
  const ruleLabel = (rule: string) => (isFilterRule(rule) ? t(`filterRules.${rule}`) : rule);
  const fieldLabel = (name: string) => (isFieldName(name) ? t(`fields.${name}`) : name);
  const bodyId = useId();
  const sender = message.from_name || message.from_address || t('threadDetail.unknownSender');
  const kind = message.sender_kind ?? 'unknown';
  const at = dayjs(message.internal_date);
  const { exclusion } = message;

  return (
    <article
      className={styles.message}
      data-kind={kind}
      data-excluded={exclusion ? true : undefined}
      aria-label={t('threadDetail.messageFrom', { sender })}
    >
      <span
        className={styles.messageAvatar}
        style={{ '--hue': hueOf(message.from_address) } as CSSProperties}
        aria-hidden="true"
      >
        {initials(message.from_name || message.from_address)}
      </span>
      <div className={styles.messageBody}>
        <button
          type="button"
          className={styles.messageHead}
          aria-expanded={expanded}
          aria-controls={bodyId}
          onClick={onToggle}
        >
          <span className={styles.sender}>
            <strong>{sender}</strong>
            {message.from_name && message.from_address && (
              <span className={styles.address}>{message.from_address}</span>
            )}
          </span>
          <span className={styles.kind} data-kind={kind}>
            {t(`senderKinds.${kind}`)}
          </span>
          {exclusion && (
            <span className={styles.excludedTag}>
              <Ban size={12} aria-hidden="true" />
              {t(`exclusionKinds.${exclusion.kind}`)}
            </span>
          )}
          <time className={styles.time} dateTime={message.internal_date}>
            {at.format(t('threads.formats.dateTime'))}
          </time>
          <ChevronDown size={16} className={styles.chevron} aria-hidden="true" />
        </button>

        {expanded && (
          <div id={bodyId} className={styles.messageContent}>
            {(onAnnotate || !exclusion || message.locked_fields.length > 0) && (
              <div className={styles.messageActions}>
                {message.locked_fields.length > 0 && (
                  <p className={styles.messageLocked}>
                    <Lock size={12} aria-hidden="true" />
                    {t('threadDetail.model.lockedFields', {
                      fields: message.locked_fields
                        .map(fieldLabel)
                        .join(t('threadDetail.listSeparator')),
                    })}
                  </p>
                )}
                {onAnnotate && (
                  <AnnotateMenu
                    fields={MESSAGE_FIELDS}
                    label={t('annotations.menuOf', {
                      part: t('threadDetail.messageFrom', { sender }),
                    })}
                    onSelect={(field) => onAnnotate({ field, message })}
                  />
                )}
                {!exclusion && (
                  <Button size="small" type="text" icon={<Forward size={14} />} onClick={onForward}>
                    {t('forwarding.forwardMessage')}
                  </Button>
                )}
              </div>
            )}
            <dl className={styles.envelope}>
              <dt>{t('threadDetail.envelope.to')}</dt>
              <dd>{message.to_addresses.join(', ') || '–'}</dd>
              {message.cc_addresses.length > 0 && (
                <>
                  <dt>{t('threadDetail.envelope.cc')}</dt>
                  <dd>{message.cc_addresses.join(', ')}</dd>
                </>
              )}
              <dt>{t('threadDetail.envelope.groups')}</dt>
              <dd>
                <GroupTags groups={message.groups} max={4} />
              </dd>
              {message.rfc_message_id && (
                <>
                  <dt>{t('threadDetail.envelope.messageId')}</dt>
                  <dd>
                    <Typography.Text className={styles.mono} copyable>
                      {message.rfc_message_id}
                    </Typography.Text>
                  </dd>
                </>
              )}
            </dl>

            {message.attachment_names.length > 0 && (
              <ul
                className={styles.attachments}
                aria-label={t('threadDetail.envelope.attachments')}
              >
                {message.attachment_names.map((name, i) => (
                  <li key={`${name}-${i}`}>
                    <Paperclip size={12} aria-hidden="true" />
                    {name}
                  </li>
                ))}
              </ul>
            )}

            {exclusion && (
              <div className={styles.exclusion} role="note">
                <Ban size={15} aria-hidden="true" />
                <span>
                  <strong>
                    {t('threadDetail.excluded', { kind: t(`exclusionKinds.${exclusion.kind}`) })}
                  </strong>
                  <span>
                    {ruleLabel(exclusion.rule)}
                    {exclusion.detail && <code>{exclusion.detail}</code>}
                  </span>
                </span>
              </div>
            )}

            <BodyView message={message} mode={mode} />
          </div>
        )}
      </div>
    </article>
  );
}
