import { Alert, Button, Form, Modal, Select, Switch } from 'antd';
import dayjs from 'dayjs';
import { Paperclip } from 'lucide-react';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { isApiError } from '@/api/client';
import type { ForwardInput, ForwardPreview } from '@/api/forwards';
import {
  MAX_FORWARD_USERS,
  useCreateForward,
  useForwardRecipients,
  usePreviewForward,
} from '@/api/forwards';
import { describeDetailCode, describeError } from '@/app/errorMessage';

import styles from './ThreadDetailPage.module.css';

type ForwardFields = Omit<ForwardInput, 'message_id'>;

interface ForwardDialogProps {
  threadId: number;
  messageId: number | null;
  onClose: () => void;
}

/** The server previews the actual recipients and the messages visible to the requester. */
export function ForwardDialog({ threadId, messageId, onClose }: ForwardDialogProps) {
  const { t } = useTranslation();
  const [form] = Form.useForm<ForwardFields>();
  const recipients = useForwardRecipients(threadId);
  const previewForward = usePreviewForward(threadId);
  const create = useCreateForward(threadId);
  const [draft, setDraft] = useState<{ input: ForwardInput; preview: ForwardPreview }>();
  const [error, setError] = useState<string>();
  const sending = useRef(false);
  const pending = previewForward.isPending || create.isPending;

  const preview = async (fields: ForwardFields) => {
    setDraft(undefined);
    setError(undefined);
    const input: ForwardInput = {
      ...fields,
      message_id: messageId,
      user_ids: fields.user_ids ?? [],
      scope_id: fields.scope_id ?? null,
      group_id: fields.group_id ?? null,
    };
    if (!input.user_ids.length && input.scope_id === null && input.group_id === null) {
      setError(t('errors.details.recipients_required'));
      return;
    }
    try {
      const result = await previewForward.mutateAsync(input);
      setDraft({ input, preview: result });
    } catch (failure) {
      setError(describeError(failure, t));
    }
  };

  const send = async () => {
    if (!draft || draft.preview.refusal || sending.current) return;
    sending.current = true;
    setError(undefined);
    try {
      await create.mutateAsync(draft);
      onClose();
    } catch (failure) {
      if (isApiError(failure) && failure.isServerSide) {
        setError(t('forwarding.submitUnconfirmed'));
      } else {
        setDraft(undefined);
        setError(describeError(failure, t));
      }
    } finally {
      sending.current = false;
    }
  };

  return (
    <Modal
      open
      title={t(messageId === null ? 'forwarding.forwardThread' : 'forwarding.forwardMessage')}
      width={680}
      styles={{ body: { maxHeight: '65vh', overflowY: 'auto' } }}
      closable={!pending}
      keyboard={!pending}
      mask={{ closable: !pending }}
      onCancel={onClose}
      footer={
        <>
          <Button disabled={pending} onClick={onClose}>
            {t('list.cancel')}
          </Button>
          {draft ? (
            <>
              <Button disabled={pending} onClick={() => setDraft(undefined)}>
                {t('forwarding.editOptions')}
              </Button>
              {!draft.preview.refusal && (
                <Button type="primary" loading={create.isPending} onClick={() => void send()}>
                  {t(draft.input.review ? 'forwarding.submitReview' : 'forwarding.send')}
                </Button>
              )}
            </>
          ) : (
            <Button
              type="primary"
              loading={previewForward.isPending}
              disabled={!recipients.data}
              onClick={() => form.submit()}
            >
              {t('forwarding.preview')}
            </Button>
          )}
        </>
      }
    >
      {recipients.isError && !recipients.data && (
        <Alert
          type="error"
          showIcon
          title={describeError(recipients.error, t)}
          action={
            <Button size="small" onClick={() => void recipients.refetch()}>
              {t('threadDetail.error.retry')}
            </Button>
          }
        />
      )}
      {messageId === null && !draft && (
        <p className={styles.forwardNote}>{t('forwarding.visibleOnly')}</p>
      )}
      <Form<ForwardFields>
        form={form}
        hidden={!!draft}
        layout="vertical"
        requiredMark={false}
        disabled={!recipients.data || pending}
        initialValues={{ user_ids: [], scope_id: null, group_id: null, review: false }}
        onValuesChange={() => {
          setDraft(undefined);
          setError(undefined);
        }}
        onFinish={(fields) => void preview(fields)}
      >
        <Form.Item name="user_ids" label={t('forwarding.colleagues')}>
          <Select
            mode="multiple"
            allowClear
            maxCount={MAX_FORWARD_USERS}
            loading={recipients.isPending}
            showSearch={{ optionFilterProp: 'label' }}
            options={recipients.data?.users.map(({ id, name, email }) => ({
              value: id,
              label: name ? `${name} · ${email}` : email,
            }))}
          />
        </Form.Item>
        <Form.Item name="scope_id" label={t('forwarding.department')}>
          <Select
            allowClear
            showSearch={{ optionFilterProp: 'label' }}
            options={recipients.data?.scopes.map(({ id, name }) => ({ value: id, label: name }))}
          />
        </Form.Item>
        <Form.Item name="group_id" label={t('forwarding.group')}>
          <Select
            allowClear
            showSearch={{ optionFilterProp: 'label' }}
            options={recipients.data?.groups.map(({ id, name, address }) => ({
              value: id,
              label: `${name} · ${address}`,
            }))}
          />
        </Form.Item>
        <Form.Item name="review" label={t('forwarding.requireReview')} valuePropName="checked">
          <Switch aria-label={t('forwarding.requireReview')} />
        </Form.Item>
      </Form>
      {error && <Alert type="error" showIcon title={error} />}
      {draft && <PreviewContent preview={draft.preview} />}
    </Modal>
  );
}

function PreviewContent({ preview }: { preview: ForwardPreview }) {
  const { t, i18n } = useTranslation();
  const bytes = new Intl.NumberFormat(i18n.resolvedLanguage, { style: 'unit', unit: 'byte' });
  return (
    <section className={styles.forwardPreview} aria-labelledby="forward-preview">
      <h3 id="forward-preview">{t('forwarding.preview')}</h3>
      {preview.refusal && (
        <Alert type="error" showIcon title={describeDetailCode(preview.refusal, t)} />
      )}
      <dl className={styles.envelope}>
        <dt>{t('forwarding.actualRecipients')}</dt>
        <dd>{preview.recipients.join(t('threadDetail.listSeparator'))}</dd>
        {preview.subject && (
          <>
            <dt>{t('forwarding.subject')}</dt>
            <dd>{preview.subject}</dd>
          </>
        )}
      </dl>
      <ol className={styles.forwardList}>
        {preview.messages.map((message) => {
          const kind = message.sender_kind ?? 'unknown';
          return (
            <li key={message.id} className={styles.pane}>
              <div className={styles.forwardMessageHead}>
                <strong>{message.subject || t('threads.noSubject')}</strong>
                <span className={styles.kind} data-kind={kind}>
                  {t(`senderKinds.${kind}`)}
                </span>
                <span className={styles.address}>
                  {[message.from_name, message.from_address].filter(Boolean).join(' · ') ||
                    t('threadDetail.unknownSender')}
                </span>
                <time className={styles.time} dateTime={message.sent_at}>
                  {dayjs(message.sent_at).format(t('threads.formats.dateTime'))}
                </time>
              </div>
              {message.body_text && <div className={styles.text}>{message.body_text}</div>}
              {message.attachments.length > 0 && (
                <ul
                  className={styles.forwardAttachments}
                  aria-label={t('threadDetail.envelope.attachments')}
                >
                  {message.attachments.map((file, index) => (
                    <li key={`${file.filename}-${index}`}>
                      <Paperclip size={12} aria-hidden="true" />
                      {file.filename} · {bytes.format(file.size)}
                    </li>
                  ))}
                </ul>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
