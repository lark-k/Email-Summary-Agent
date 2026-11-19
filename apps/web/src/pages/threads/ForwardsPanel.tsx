import { Alert, Button, Popconfirm, Skeleton, Space, Tag } from 'antd';
import dayjs from 'dayjs';
import { Forward } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { ForwardAction, ForwardItem } from '@/api/forwards';
import { useForwardAction, useForwards } from '@/api/forwards';
import { useMe } from '@/api/session';
import { describeDetailCode, describeError } from '@/app/errorMessage';
import { Panel, PanelHeader } from '@/components/Panel';

import styles from './ThreadDetailPage.module.css';

const STATUS_COLORS = {
  pending: 'default',
  pending_review: 'processing',
  sent: 'success',
  rejected: 'default',
  failed: 'error',
} as const;

export function ForwardsPanel({ threadId, index }: { threadId: number; index: number }) {
  const { t } = useTranslation();
  const viewer = useMe().data;
  const forwards = useForwards(threadId);
  const action = useForwardAction(threadId);
  const [actionError, setActionError] = useState<string>();
  const admin = viewer?.role === 'admin';

  const run = async (id: number, next: ForwardAction) => {
    setActionError(undefined);
    try {
      await action.mutateAsync({ id, action: next });
    } catch (failure) {
      setActionError(describeError(failure, t));
    }
  };

  return (
    <Panel index={index} className={styles.messages} aria-labelledby="thread-forwards">
      <PanelHeader
        id="thread-forwards"
        title={
          <span className={styles.messagesTitle}>
            <Forward size={16} aria-hidden="true" />
            {t('forwarding.history')}
          </span>
        }
      />
      {forwards.isError && (
        <Alert
          type="error"
          showIcon
          title={describeError(forwards.error, t)}
          action={
            <Button
              size="small"
              loading={forwards.isFetching}
              onClick={() => void forwards.refetch()}
            >
              {t('threadDetail.error.retry')}
            </Button>
          }
        />
      )}
      {actionError && <Alert type="error" showIcon title={actionError} />}
      {forwards.isPending && <Skeleton active title={false} paragraph={{ rows: 2 }} />}
      {forwards.data?.length === 0 && <p className={styles.forwardNote}>{t('forwarding.empty')}</p>}
      {!!forwards.data?.length && (
        <ul className={styles.forwardList}>
          {forwards.data.map((item) => {
            const actions: ForwardAction[] = [];
            if (admin && item.status === 'pending_review') actions.push('approve', 'reject');
            if (item.status === 'failed' && (admin || item.requester.id === viewer?.id)) {
              actions.push('retry');
            }
            return (
              <li key={item.id} className={styles.forwardRecord}>
                <ForwardRecord item={item} />
                {actions.length > 0 && (
                  <Space wrap>
                    {actions.map((next) => (
                      <Popconfirm
                        key={next}
                        title={t(`forwarding.actions.${next}.confirm`)}
                        okText={t(`forwarding.actions.${next}.label`)}
                        cancelText={t('list.cancel')}
                        onConfirm={() => run(item.id, next)}
                      >
                        <Button
                          size="small"
                          danger={next === 'reject'}
                          disabled={action.isPending}
                          loading={
                            action.isPending &&
                            action.variables?.id === item.id &&
                            action.variables.action === next
                          }
                        >
                          {t(`forwarding.actions.${next}.label`)}
                        </Button>
                      </Popconfirm>
                    ))}
                  </Space>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </Panel>
  );
}

function ForwardRecord({ item }: { item: ForwardItem }) {
  const { t } = useTranslation();
  const when = (date: string) => dayjs(date).format(t('threads.formats.dateTime'));
  return (
    <>
      <div className={styles.forwardRecordHead}>
        <strong>{item.subject || t('threads.noSubject')}</strong>
        <Tag color={STATUS_COLORS[item.status]}>{t(`forwarding.status.${item.status}`)}</Tag>
      </div>
      <dl className={styles.envelope}>
        <dt>{t('forwarding.target')}</dt>
        <dd>{t(`forwarding.targets.${item.target}`)}</dd>
        <dt>{t('forwarding.requester')}</dt>
        <dd>
          {item.requester.name || item.requester.email} ·{' '}
          <time dateTime={item.created_at}>{when(item.created_at)}</time>
        </dd>
        <dt>{t('forwarding.reviewer')}</dt>
        <dd>
          {item.reviewer ? (
            <>
              {item.reviewer.name || item.reviewer.email} ·{' '}
              {t(item.status === 'rejected' ? 'forwarding.reviewRejected' : 'forwarding.approved')}
              {item.reviewed_at && (
                <>
                  {' · '}
                  <time dateTime={item.reviewed_at}>{when(item.reviewed_at)}</time>
                </>
              )}
            </>
          ) : (
            t(
              item.reviewed_at
                ? 'forwarding.reviewUnavailable'
                : item.review_required
                  ? item.status === 'pending_review'
                    ? 'forwarding.awaitingReviewer'
                    : 'forwarding.notReviewed'
                  : 'forwarding.noReview',
            )
          )}
        </dd>
      </dl>
      {item.error_code && (
        <Alert type="error" showIcon title={describeDetailCode(item.error_code, t)} />
      )}
      <ul className={styles.forwardList} aria-label={t('forwarding.actualRecipients')}>
        {item.deliveries.map((delivery) => (
          <li key={delivery.id} className={styles.forwardDelivery}>
            <span>{delivery.recipient}</span>
            <Tag color={STATUS_COLORS[delivery.status]}>
              {t(
                item.status === 'rejected' && delivery.status === 'pending'
                  ? 'forwarding.status.notSent'
                  : `forwarding.status.${delivery.status}`,
              )}
            </Tag>
            {delivery.sent_at && <time dateTime={delivery.sent_at}>{when(delivery.sent_at)}</time>}
            {delivery.error_code && delivery.error_code !== item.error_code && (
              <span className={styles.forwardError}>
                {describeDetailCode(delivery.error_code, t)}
              </span>
            )}
          </li>
        ))}
      </ul>
    </>
  );
}
