import { Tooltip, Typography } from 'antd';
import dayjs from 'dayjs';
import { useTranslation } from 'react-i18next';

import type { DeliveryInfo, DeliveryStatus, DigestStatus } from '@/api/digests';
import type { StatusTone } from '@/components/StatusTag';
import { StatusTag } from '@/components/StatusTag';
import { useFormat } from '@/i18n/format';

import styles from './DeliveriesPage.module.css';

const DIGEST_TONES: Record<DigestStatus, StatusTone> = {
  draft: 'neutral',
  finalized: 'info',
  sent: 'success',
  failed: 'danger',
};

const DELIVERY_TONES: Record<DeliveryStatus, StatusTone> = {
  pending: 'info',
  sent: 'success',
  failed: 'danger',
  bounced: 'warning',
};

const DELIVERY_ORDER: readonly DeliveryStatus[] = ['sent', 'pending', 'failed', 'bounced'];

export function DigestStatusTag({ status }: { status: DigestStatus }) {
  const { t } = useTranslation();
  return (
    <StatusTag tone={DIGEST_TONES[status]} live={status === 'finalized'}>
      {t(`digestStatuses.${status}`)}
    </StatusTag>
  );
}

export function DeliveryStatusTag({ status }: { status: DeliveryStatus }) {
  const { t } = useTranslation();
  return (
    <StatusTag tone={DELIVERY_TONES[status]} live={status === 'pending'}>
      {t(`deliveryStatuses.${status}`)}
    </StatusTag>
  );
}

/** How many recipients got the digest, as a count and a bar split by delivery status. */
export function RecipientSummary({ deliveries }: { deliveries: DeliveryInfo[] }) {
  const { t } = useTranslation();
  const format = useFormat();
  if (deliveries.length === 0) {
    return <span className={styles.muted}>{t('deliveries.recipients.none')}</span>;
  }
  const counts = DELIVERY_ORDER.map((status) => ({
    status,
    count: deliveries.filter((d) => d.status === status).length,
  })).filter((c) => c.count > 0);
  const sent = counts.find((c) => c.status === 'sent')?.count ?? 0;
  const problems =
    deliveries.length - sent - (counts.find((c) => c.status === 'pending')?.count ?? 0);

  return (
    <Tooltip
      title={counts
        .map((c) => `${t(`deliveryStatuses.${c.status}`)} ${format.number(c.count)}`)
        .join(' · ')}
    >
      <span className={styles.recipients}>
        <span className={styles.recipientText}>
          {t('deliveries.recipients.sent', {
            sent: format.number(sent),
            total: format.number(deliveries.length),
          })}
          {problems > 0 && (
            <span className={styles.problems}>
              {t('deliveries.recipients.problems', { count: problems })}
            </span>
          )}
        </span>
        <span className={styles.recipientBar} aria-hidden="true">
          {counts.map((c) => (
            <span key={c.status} data-status={c.status} style={{ flexGrow: c.count }} />
          ))}
        </span>
      </span>
    </Tooltip>
  );
}

/** One row per recipient of an issued digest. */
export function DeliveryRows({ deliveries }: { deliveries: DeliveryInfo[] }) {
  const { t } = useTranslation();
  const format = useFormat();
  return (
    <table className={styles.deliveries} aria-label={t('deliveries.columns.recipients')}>
      <thead>
        <tr>
          <th scope="col">{t('deliveries.recipient.address')}</th>
          <th scope="col">{t('deliveries.recipient.status')}</th>
          <th scope="col">{t('deliveries.recipient.attempts')}</th>
          <th scope="col">{t('deliveries.recipient.messageId')}</th>
          <th scope="col">{t('deliveries.recipient.error')}</th>
          <th scope="col">{t('deliveries.recipient.updated')}</th>
        </tr>
      </thead>
      <tbody>
        {deliveries.map((d) => (
          <tr key={d.id}>
            <td className={styles.address}>{d.recipient}</td>
            <td>
              <DeliveryStatusTag status={d.status} />
            </td>
            <td className="tabular">{format.number(d.attempts)}</td>
            <td>
              {d.provider_message_id ? (
                <Typography.Text
                  className={styles.mono}
                  copyable={{
                    text: d.provider_message_id,
                    tooltips: [t('threadDetail.copy'), t('threadDetail.copied')],
                  }}
                  ellipsis
                >
                  {d.provider_message_id}
                </Typography.Text>
              ) : (
                <span className={styles.muted}>–</span>
              )}
            </td>
            <td>
              {d.error_code ? (
                <span className={styles.error}>
                  <code>{d.error_code}</code>
                  {d.error_detail && <span>{d.error_detail}</span>}
                </span>
              ) : (
                <span className={styles.muted}>–</span>
              )}
            </td>
            <td className={styles.muted}>
              {dayjs(d.sent_at ?? d.updated_at).format(t('threads.formats.dateTime'))}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
