import type { UseQueryResult } from '@tanstack/react-query';
import { Alert, App, Button, Checkbox, Modal, Popconfirm, Radio, Segmented } from 'antd';
import dayjs from 'dayjs';
import {
  ArrowDown,
  ArrowRight,
  BadgeCheck,
  FlaskConical,
  Library,
  MessageSquareQuote,
  PenLine,
  Repeat,
} from 'lucide-react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { AnnotationItem, Purpose } from '@/api/annotations';
import {
  duplicateConflictOf,
  useAdjudicateAnnotation,
  useChangePurpose,
  useConfirmAnnotation,
  useRevokeAnnotation,
  useWithdrawConfirmation,
} from '@/api/annotations';
import { useIsAdmin, useMe } from '@/api/session';
import type { ThreadDetail } from '@/api/threads';
import { describeError } from '@/app/errorMessage';
import { useReportError } from '@/app/useReportError';
import { Panel, PanelHeader } from '@/components/Panel';

import { isLongText } from './annotationFields';
import styles from './Annotations.module.css';
import { useValueLabel } from './useValueLabel';

const PURPOSE_ICONS = { example: Library, eval_case: FlaskConical } as const;
const other = (purpose: Purpose): Purpose => (purpose === 'example' ? 'eval_case' : 'example');

/** Explains a refused confirmation; a duplicate of the other purpose says which one it is. */
function useReportConfirmError() {
  const { t } = useTranslation();
  const { notification } = App.useApp();
  const report = useReportError();
  return (error: unknown) => {
    const duplicate = duplicateConflictOf(error);
    if (!duplicate) {
      report(error);
      return;
    }
    const purpose = t(`annotations.purposes.${duplicate.purpose}`);
    notification.error({
      key: 'cross_purpose_duplicate',
      title: t('annotations.duplicate.title'),
      description: `${t(`annotations.duplicate.matches.${duplicate.match}`, { purpose })} ${t(
        'annotations.duplicate.hint',
        { purpose },
      )}`,
      placement: 'bottomRight',
    });
  };
}

function PurposeChip({ purpose }: { purpose: Purpose }) {
  const { t } = useTranslation();
  const Icon = PURPOSE_ICONS[purpose];
  return (
    <span className={styles.purpose} data-purpose={purpose}>
      <Icon size={12} aria-hidden="true" />
      {t('annotations.usedAs', { purpose: t(`annotations.purposes.${purpose}`) })}
    </span>
  );
}

interface AnnotationsPanelProps {
  thread: ThreadDetail;
  annotations: UseQueryResult<AnnotationItem[]>;
  index: number;
}

/** The thread's corrections, newest first, and their confirmation as examples or eval cases. */
export function AnnotationsPanel({ thread, annotations, index }: AnnotationsPanelProps) {
  const { t } = useTranslation();
  const admin = useIsAdmin();
  const [showAll, setShowAll] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const items = annotations.data ?? [];
  const active = items.filter((item) => item.status === 'active');
  const confirmed = active.filter((item) => item.confirmation_status === 'confirmed');
  const pending = active.filter(
    (item) => item.is_final !== false && item.confirmation_status === 'pending',
  );
  const anchor = confirmed[0];
  const purpose = anchor?.purpose ?? null;
  const filterable = active.length > 0 && active.length < items.length;
  const shown = filterable && !showAll ? active : items;

  return (
    <Panel index={index} aria-labelledby="thread-annotations">
      <PanelHeader
        id="thread-annotations"
        title={
          <span className={styles.panelTitle}>
            <PenLine size={16} aria-hidden="true" />
            {t('annotations.title')}
          </span>
        }
        subtitle={t('annotations.subtitle')}
        extra={
          <div className={styles.panelTools}>
            {purpose && <PurposeChip purpose={purpose} />}
            {admin && anchor && purpose && (
              <ChangePurpose
                thread={thread}
                anchorId={anchor.id}
                count={confirmed.length}
                purpose={purpose}
              />
            )}
            {admin && pending.length > 0 && (
              <Button
                size="small"
                type="primary"
                icon={<BadgeCheck size={14} />}
                onClick={() => setConfirming(true)}
              >
                {t('annotations.confirm.open', { count: pending.length })}
              </Button>
            )}
          </div>
        }
      />

      {annotations.isPending ? (
        <div className={styles.loading} role="status" aria-label={t('annotations.loading')}>
          <span />
          <span />
        </div>
      ) : annotations.error && !annotations.data ? (
        <div className={styles.inlineError} role="alert">
          <span>{describeError(annotations.error, t)}</span>
          <Button
            size="small"
            loading={annotations.isFetching}
            onClick={() => void annotations.refetch()}
          >
            {t('list.retry')}
          </Button>
        </div>
      ) : items.length === 0 ? (
        <p className={styles.empty}>
          {admin ? t('annotations.empty.admin') : t('annotations.empty.viewer')}
        </p>
      ) : (
        <>
          {active.some((item) => item.review_status === 'disputed') && (
            <Alert type="warning" showIcon title={t('labeling.dispute')} />
          )}
          {filterable && (
            <Segmented<'active' | 'all'>
              size="small"
              className={styles.filter}
              value={showAll ? 'all' : 'active'}
              onChange={(value) => setShowAll(value === 'all')}
              aria-label={t('annotations.filter.label')}
              options={[
                {
                  value: 'active',
                  label: t('annotations.filter.active', { count: active.length }),
                },
                { value: 'all', label: t('annotations.filter.all', { count: items.length }) },
              ]}
            />
          )}
          <ol className={styles.list}>
            {shown.map((item) => (
              <li key={item.id}>
                <AnnotationRow
                  item={item}
                  thread={thread}
                  admin={admin}
                  confirmedCount={confirmed.length}
                />
              </li>
            ))}
          </ol>
        </>
      )}

      <ConfirmDialog
        open={confirming}
        thread={thread}
        pending={pending}
        purpose={purpose}
        onClose={() => setConfirming(false)}
      />
    </Panel>
  );
}

function AnnotationRow({
  item,
  thread,
  admin,
  confirmedCount,
}: {
  item: AnnotationItem;
  thread: ThreadDetail;
  admin: boolean;
  confirmedCount: number;
}) {
  const { t } = useTranslation();
  const { message: toast } = App.useApp();
  const me = useMe().data;
  const label = useValueLabel();
  const decide = useAdjudicateAnnotation(thread.id);
  const revoke = useRevokeAnnotation(thread.id);
  const withdraw = useWithdrawConfirmation(thread.id);
  const message = thread.messages.find((m) => m.id === item.message_id);
  const long = isLongText(item.field);
  const fieldName = t(`fields.${item.field}`);
  const person = (id: number | null) =>
    id === me?.id ? t('annotations.by.you') : t('annotations.by.admin', { id });
  const date = (value: string) => dayjs(value).format(t('threads.formats.dateTime'));
  const isActive = item.status === 'active';
  const effective = isActive && item.is_final !== false;
  const isConfirmed = effective && item.confirmation_status === 'confirmed';
  const accepted = item.action === 'accept';
  const Arrow = long ? ArrowDown : ArrowRight;

  return (
    <article
      className={styles.item}
      data-status={item.status}
      aria-label={t('annotations.item', { field: fieldName })}
    >
      <div className={styles.itemHead}>
        <strong className={styles.field}>{fieldName}</strong>
        {message && (
          <span className={styles.scope}>
            {t('annotations.onMessage', {
              sender: message.from_name || message.from_address || t('threadDetail.unknownSender'),
            })}
          </span>
        )}
        <span className={styles.state} data-status={item.status}>
          {isActive && !effective
            ? t(`labeling.status.${item.review_status ?? 'labeled'}`)
            : t(`annotations.statuses.${item.status}`)}
        </span>
        {effective && item.review_status === 'reviewed' && (
          <span className={styles.state}>{t('labeling.status.reviewed')}</span>
        )}
        {effective &&
          (isConfirmed && item.purpose ? (
            <PurposeChip purpose={item.purpose} />
          ) : (
            <span className={styles.state} data-status="pending">
              {t(accepted ? 'annotations.pendingPurpose' : 'annotations.pending')}
            </span>
          ))}
      </div>

      <div className={styles.change} data-long={long || undefined}>
        {accepted ? (
          <span className={styles.newValue}>
            {t('annotations.categoryAccepted', { category: label(item.field, item.new_value) })}
          </span>
        ) : (
          <>
            <span className={styles.oldValue}>
              <span className={styles.visuallyHidden}>{t('annotations.before')}</span>
              {label(item.field, item.old_value)}
            </span>
            <Arrow size={14} className={styles.arrow} aria-hidden="true" />
            <span className={styles.newValue}>
              <span className={styles.visuallyHidden}>{t('annotations.after')}</span>
              {label(item.field, item.new_value)}
            </span>
          </>
        )}
      </div>

      {item.reason && (
        <p className={styles.reason}>
          <MessageSquareQuote size={13} aria-hidden="true" />
          <span>{item.reason}</span>
        </p>
      )}

      <div className={styles.itemFoot}>
        <span className={styles.meta}>
          {t('annotations.created', {
            who:
              item.created_by_id === me?.id
                ? person(item.created_by_id)
                : item.created_by_name || person(item.created_by_id),
            date: date(item.created_at),
          })}
          {item.revoked_at && (
            <>
              <span aria-hidden="true"> · </span>
              {t('annotations.revoked', {
                who: person(item.revoked_by_id),
                date: date(item.revoked_at),
              })}
            </>
          )}
        </span>
        {admin && isActive && (
          <span className={styles.actions}>
            {isConfirmed && item.purpose && (
              <Popconfirm
                title={t('annotations.withdraw.title')}
                description={t('annotations.withdraw.description', {
                  purpose: t(`annotations.purposes.${item.purpose}`),
                })}
                okText={t('annotations.withdraw.ok')}
                cancelText={t('list.cancel')}
                onConfirm={() =>
                  withdraw
                    .mutateAsync(item.id)
                    .then(() => void toast.success(t('annotations.withdraw.done')))
                }
              >
                <Button size="small" type="text" loading={withdraw.isPending}>
                  {t('annotations.withdraw.action')}
                </Button>
              </Popconfirm>
            )}
            {item.review_status === 'disputed' && (
              <Popconfirm
                title={t('labeling.confirm')}
                okText={t('labeling.choose')}
                onConfirm={() => decide.mutate(item.id)}
              >
                <Button size="small" loading={decide.isPending}>
                  {t('labeling.choose')}
                </Button>
              </Popconfirm>
            )}
            {me?.id === item.created_by_id && (
              <Popconfirm
                title={t('annotations.revoke.title')}
                description={
                  <span className={styles.popText}>
                    {t(
                      accepted
                        ? 'annotations.revoke.acceptEffect'
                        : 'annotations.revoke.description',
                    )}
                    {confirmedCount > 0 &&
                      ` ${t('annotations.resetsConfirmations', { count: confirmedCount })}`}
                  </span>
                }
                okText={t('annotations.revoke.ok')}
                okButtonProps={{ danger: true }}
                cancelText={t('list.cancel')}
                onConfirm={() =>
                  revoke
                    .mutateAsync(item.id)
                    .then(
                      () =>
                        void toast.success(
                          accepted
                            ? t('annotations.revoke.acceptDone')
                            : t('annotations.revoke.done', { field: fieldName }),
                        ),
                    )
                }
              >
                <Button size="small" type="text" danger loading={revoke.isPending}>
                  {t('annotations.revoke.action')}
                </Button>
              </Popconfirm>
            )}
          </span>
        )}
      </div>
    </article>
  );
}

/** Moves the thread's confirmations to the other purpose; any one of them names the thread. */
function ChangePurpose({
  thread,
  anchorId,
  count,
  purpose,
}: {
  thread: ThreadDetail;
  anchorId: number;
  count: number;
  purpose: Purpose;
}) {
  const { t } = useTranslation();
  const { message: toast } = App.useApp();
  const change = useChangePurpose(thread.id);
  const onError = useReportConfirmError();
  const next = other(purpose);
  const nextName = t(`annotations.purposes.${next}`);
  return (
    <Popconfirm
      title={t('annotations.change.title', { purpose: nextName })}
      description={
        <span className={styles.popText}>{t('annotations.change.description', { count })}</span>
      }
      okText={t('annotations.change.ok')}
      cancelText={t('list.cancel')}
      onConfirm={() =>
        change
          .mutateAsync({ annotationId: anchorId, purpose: next })
          .then(
            () => void toast.success(t('annotations.change.done', { purpose: nextName })),
            onError,
          )
      }
    >
      <Button size="small" icon={<Repeat size={13} />} loading={change.isPending}>
        {t('annotations.change.action')}
      </Button>
    </Popconfirm>
  );
}

type Choice = 'auto' | Purpose;

function ConfirmDialog({
  open,
  thread,
  pending,
  purpose,
  onClose,
}: {
  open: boolean;
  thread: ThreadDetail;
  pending: AnnotationItem[];
  purpose: Purpose | null;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  return (
    <Modal
      open={open}
      title={t('annotations.confirm.title')}
      onCancel={onClose}
      footer={null}
      width={560}
      destroyOnHidden
    >
      <ConfirmForm thread={thread} pending={pending} purpose={purpose} onClose={onClose} />
    </Modal>
  );
}

function ConfirmForm({
  thread,
  pending,
  purpose,
  onClose,
}: {
  thread: ThreadDetail;
  pending: AnnotationItem[];
  purpose: Purpose | null;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { message: toast } = App.useApp();
  const label = useValueLabel();
  const confirm = useConfirmAnnotation(thread.id);
  const onError = useReportConfirmError();
  const [selected, setSelected] = useState(() => pending.map((item) => item.id));
  const [choice, setChoice] = useState<Choice>('auto');
  const [running, setRunning] = useState(false);
  const id = useId();
  const chosen = selected.filter((id) => pending.some((item) => item.id === id));

  const submit = async () => {
    setRunning(true);
    let done = 0;
    let result: Purpose | undefined;
    for (const annotationId of chosen) {
      try {
        const row = await confirm.mutateAsync({
          annotationId,
          purpose: purpose ?? (choice === 'auto' ? undefined : choice),
        });
        done += 1;
        result = row.purpose;
      } catch (error) {
        onError(error);
        break;
      }
    }
    setRunning(false);
    if (result) {
      void toast.success(
        t('annotations.confirm.done', {
          count: done,
          purpose: t(`annotations.purposes.${result}`),
        }),
      );
    }
    if (done === chosen.length) onClose();
  };

  return (
    <div className={styles.confirmForm}>
      <p className={styles.dialogIntro}>{t('annotations.confirm.intro')}</p>

      <div className={styles.fieldGroup} role="group" aria-labelledby={`${id}-which`}>
        <span id={`${id}-which`} className={styles.groupLabel}>
          {t('annotations.confirm.which')}
        </span>
        <Checkbox.Group
          className={styles.checks}
          value={chosen}
          onChange={(values) => setSelected(values)}
          disabled={running}
          options={pending.map((item) => ({
            value: item.id,
            label: (
              <span className={styles.checkLabel}>
                <strong>{t(`fields.${item.field}`)}</strong>
                <span>{label(item.field, item.new_value)}</span>
              </span>
            ),
          }))}
        />
      </div>

      <div className={styles.fieldGroup} role="group" aria-labelledby={`${id}-purpose`}>
        <span id={`${id}-purpose`} className={styles.groupLabel}>
          {t('annotations.confirm.purpose')}
        </span>
        {purpose ? (
          <p className={styles.inherited}>
            <PurposeChip purpose={purpose} />
            <span>{t('annotations.confirm.inherited')}</span>
          </p>
        ) : (
          <Radio.Group
            className={styles.purposes}
            value={choice}
            onChange={(event) => setChoice(event.target.value as Choice)}
            disabled={running}
            options={(['auto', 'example', 'eval_case'] as const).map((value) => ({
              value,
              label: (
                <span className={styles.purposeOption}>
                  <strong>{t(`annotations.confirm.choices.${value}.label`)}</strong>
                  <span>{t(`annotations.confirm.choices.${value}.hint`)}</span>
                </span>
              ),
            }))}
          />
        )}
      </div>

      <div className={styles.dialogFooter}>
        <Button onClick={onClose} disabled={running}>
          {t('list.cancel')}
        </Button>
        <Button
          type="primary"
          icon={<BadgeCheck size={14} />}
          loading={running}
          disabled={chosen.length === 0}
          onClick={() => void submit()}
        >
          {t('annotations.confirm.submit', { count: chosen.length })}
        </Button>
      </div>
    </div>
  );
}
