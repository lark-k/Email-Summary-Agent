import type { FormRule } from 'antd';
import { App, Button, Form, Input, Modal, Radio, Select } from 'antd';
import dayjs from 'dayjs';
import { FileText, Lock } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { AnnotationField, AnnotationItem } from '@/api/annotations';
import { MAX_REASON, useAnnotate } from '@/api/annotations';
import { PRIORITIES } from '@/api/overview';
import { useGroups, useOfficialCategories } from '@/api/settings';
import type { ThreadDetail } from '@/api/threads';
import { useCategoryName } from '@/i18n/useCategoryName';
import { useSaveErrors } from '@/pages/settings/useSaveErrors';

import type { AnnotationTarget } from './annotationFields';
import { currentValue, isLongText, normalizeValue, sameValue } from './annotationFields';
import styles from './Annotations.module.css';
import { useValueLabel } from './useValueLabel';

const MAX_TEXT = 50_000;
const FORM_FIELDS = ['value', 'reason'] as const;

interface AnnotateForm {
  value: unknown;
  reason: string;
}

interface AnnotateDialogProps {
  thread: ThreadDetail;
  /** The field being corrected; null while closed. */
  target: AnnotationTarget | null;
  /** The current user's revision of this field, if any. */
  replaces: AnnotationItem | undefined;
  /** Confirmed annotations of the thread, which any new annotation sends back to pending. */
  confirmed: number;
  onClose: () => void;
}

/** The form value for a stored value; radio groups cannot hold null. */
function formValueOf(field: AnnotationField, value: unknown): unknown {
  if (field === 'exclusion') return value ?? '';
  return value ?? undefined;
}

export function AnnotateDialog({
  thread,
  target,
  replaces,
  confirmed,
  onClose,
}: AnnotateDialogProps) {
  const { t } = useTranslation();
  const field = target?.field;
  return (
    <Modal
      open={target !== null}
      title={
        field === 'category'
          ? t('annotations.dialog.reviewCategory')
          : field && t('annotations.dialog.title', { field: t(`fields.${field}`) })
      }
      onCancel={onClose}
      footer={null}
      width={field === 'cleaned_body' ? 760 : 560}
      destroyOnHidden
    >
      {target && (
        <AnnotateForm
          thread={thread}
          target={target}
          replaces={replaces}
          confirmed={confirmed}
          onClose={onClose}
        />
      )}
    </Modal>
  );
}

function AnnotateForm({
  thread,
  target,
  replaces,
  confirmed,
  onClose,
}: AnnotateDialogProps & { target: AnnotationTarget }) {
  const { t } = useTranslation();
  const { message: toast } = App.useApp();
  const label = useValueLabel();
  const [form] = Form.useForm<AnnotateForm>();
  const annotate = useAnnotate(thread.id);
  const onSaveError = useSaveErrors(form, FORM_FIELDS, {
    category_review_stale: 'value',
    category_inactive: 'value',
  });
  const { field } = target;
  const message = 'message' in target ? target.message : undefined;
  const isCategory = field === 'category';
  // Keep the reviewed value and version together even if a background refetch completes.
  const [initial] = useState(() => ({
    current: currentValue(target, thread),
    updatedAt: thread.classification?.updated_at,
  }));
  const current = isCategory ? initial.current : currentValue(target, thread);
  const value = Form.useWatch('value', form) as unknown;
  const unchanged = sameValue(field, isCategory ? (value ?? current) : value, current);
  const categoryLocked =
    isCategory && replaces?.new_value === current && replaces?.review_status !== 'disputed';
  const canAccept = isCategory && current != null && !categoryLocked;
  const accepting = unchanged && canAccept;

  const submit = ({ value, reason }: AnnotateForm) => {
    const same = sameValue(field, value, current);
    if (same && !canAccept) return;
    return annotate
      .mutateAsync({
        field,
        value: normalizeValue(field, value),
        action: isCategory ? (same ? 'accept' : 'correct') : undefined,
        expectedUpdatedAt: isCategory ? initial.updatedAt : undefined,
        messageId: message?.id,
        reason: reason.trim(),
      })
      .then((result) => {
        if (result.review_status === 'disputed') void toast.warning(t('labeling.dispute'));
        else
          void toast.success(
            result.action === 'accept'
              ? t('annotations.dialog.accepted')
              : t('annotations.dialog.saved', { field: t(`fields.${field}`) }),
          );
        onClose();
      }, onSaveError);
  };

  return (
    <Form<AnnotateForm>
      form={form}
      layout="vertical"
      requiredMark={false}
      disabled={annotate.isPending}
      initialValues={{ value: formValueOf(field, current), reason: '' }}
      onFinish={(values) => void submit(values)}
    >
      {message && (
        <p className={styles.dialogSource}>
          {t('annotations.dialog.message', {
            sender: message.from_name || message.from_address || t('threadDetail.unknownSender'),
            date: dayjs(message.internal_date).format(t('threads.formats.dateTime')),
          })}
        </p>
      )}

      {field !== 'cleaned_body' && (
        <div className={styles.current}>
          <span className={styles.currentLabel}>
            {t(isCategory ? 'annotations.dialog.currentCategory' : 'annotations.dialog.current')}
          </span>
          <span className={styles.currentValue} data-long={isLongText(field) || undefined}>
            {label(field, current)}
          </span>
        </div>
      )}

      <Form.Item
        name="value"
        label={t(isCategory ? 'annotations.dialog.reviewedCategory' : 'annotations.dialog.value')}
        rules={valueRules(field, {
          required: t('annotations.dialog.required'),
          tooLong: t('errors.details.string_too_long'),
        })}
        extra={field === 'cleaned_body' ? t('annotations.dialog.cleanedHint') : undefined}
      >
        <ValueEditor field={field} />
      </Form.Item>
      {field === 'cleaned_body' && message?.body_text && (
        <Button
          size="small"
          icon={<FileText size={13} />}
          className={styles.fromOriginal}
          onClick={() => form.setFieldValue('value', message.body_text)}
        >
          {t('annotations.dialog.fromOriginal')}
        </Button>
      )}

      <Form.Item
        name="reason"
        label={t('annotations.dialog.reason')}
        extra={<span className={styles.reasonHint}>{t('annotations.dialog.reasonHint')}</span>}
        rules={[{ max: MAX_REASON, message: t('errors.details.string_too_long') }]}
      >
        <Input.TextArea
          maxLength={MAX_REASON}
          showCount
          autoSize={{ minRows: 2, maxRows: 4 }}
          placeholder={t(
            accepting
              ? 'annotations.dialog.acceptPlaceholder'
              : 'annotations.dialog.reasonPlaceholder',
          )}
        />
      </Form.Item>

      <ul className={styles.effects}>
        <li>
          <Lock size={13} aria-hidden="true" />
          {accepting
            ? t('annotations.dialog.acceptEffect')
            : categoryLocked && unchanged
              ? t('annotations.dialog.alreadyReviewed')
              : t('annotations.dialog.effect')}
        </li>
        {replaces && <li>{t('annotations.dialog.replaces')}</li>}
        {confirmed > 0 && (
          <li data-warning>{t('annotations.resetsConfirmations', { count: confirmed })}</li>
        )}
      </ul>

      <div className={styles.dialogFooter}>
        <Button onClick={onClose}>{t('list.cancel')}</Button>
        <Button
          type="primary"
          htmlType="submit"
          loading={annotate.isPending}
          disabled={unchanged && !accepting}
        >
          {t(accepting ? 'annotations.dialog.accept' : 'annotations.dialog.submit')}
        </Button>
      </div>
    </Form>
  );
}

function valueRules(
  field: AnnotationField,
  messages: { required: string; tooLong: string },
): FormRule[] {
  const required = { required: true, message: messages.required };
  const short = { max: MAX_TEXT, message: messages.tooLong };
  switch (field) {
    case 'summary_en':
    case 'summary_zh':
      return [{ ...required, whitespace: true }, short];
    case 'cleaned_body':
    case 'customer':
    case 'ask':
      return [short];
    case 'exclusion':
    case 'group_ids':
      return [];
    default:
      return [required];
  }
}

/** The input for one field; Form.Item passes `value`, `onChange` and `id`. */
function ValueEditor({
  field,
  ...props
}: {
  field: AnnotationField;
  value?: unknown;
  onChange?: (value: unknown) => void;
  id?: string;
}) {
  const { t } = useTranslation();
  const categories = useOfficialCategories();
  const categoryName = useCategoryName();
  const groups = useGroups();
  const { id, value, onChange } = props;
  const radio = (options: { value: unknown; label: string }[]) => (
    <Radio.Group
      id={id}
      optionType="button"
      buttonStyle="solid"
      value={value}
      onChange={(event) => onChange?.(event.target.value)}
      options={options.map((option) => ({ ...option, value: option.value as string }))}
    />
  );
  const yesNo = () =>
    radio([
      { value: true, label: t('threadDetail.model.yes') },
      { value: false, label: t('threadDetail.model.no') },
    ]);

  switch (field) {
    case 'category':
      return (
        <Select
          id={id}
          value={value as string | undefined}
          onChange={onChange}
          loading={categories.isPending}
          showSearch={{ optionFilterProp: 'label' }}
          options={(categories.data ?? []).map((row) => ({
            value: row.code,
            label: categoryName(row.code, row.name),
          }))}
        />
      );
    case 'priority':
      return radio(
        PRIORITIES.map((priority) => ({ value: priority, label: t(`priorities.${priority}`) })),
      );
    case 'needs_reply':
    case 'is_marketing':
      return yesNo();
    case 'sender_kind':
      return radio(
        (['customer', 'internal'] as const).map((kind) => ({
          value: kind,
          label: t(`senderKinds.${kind}`),
        })),
      );
    case 'exclusion':
      return radio([
        { value: '', label: t('annotations.values.kept') },
        { value: 'marketing', label: t('exclusionKinds.marketing') },
        { value: 'system_notification', label: t('exclusionKinds.system_notification') },
      ]);
    case 'group_ids':
      return (
        <Select
          id={id}
          mode="multiple"
          value={value as number[] | undefined}
          onChange={onChange}
          loading={groups.isPending}
          placeholder={t('annotations.values.noGroups')}
          showSearch={{ optionFilterProp: 'label' }}
          options={(groups.data ?? []).map((group) => ({
            value: group.id,
            label: group.enabled
              ? group.name
              : t('overview.filters.disabledGroup', { name: group.name }),
          }))}
        />
      );
    case 'customer':
      return (
        <Input
          id={id}
          value={(value as string | undefined) ?? ''}
          onChange={(event) => onChange?.(event.target.value)}
          allowClear
          placeholder={t('annotations.dialog.emptyMeansNone')}
        />
      );
    default:
      return (
        <Input.TextArea
          id={id}
          value={(value as string | undefined) ?? ''}
          onChange={(event) => onChange?.(event.target.value)}
          autoSize={
            field === 'cleaned_body' ? { minRows: 8, maxRows: 18 } : { minRows: 3, maxRows: 10 }
          }
          className={field === 'cleaned_body' ? styles.bodyEditor : undefined}
          placeholder={field === 'ask' ? t('annotations.dialog.emptyMeansNone') : undefined}
        />
      );
  }
}
