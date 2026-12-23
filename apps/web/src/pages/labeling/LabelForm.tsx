import { Alert, Button, Input, Radio, Tag } from 'antd';
import { Check, KeyRound, LayoutGrid } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { MAX_REASON, type ReviewStatus } from '@/api/annotations';
import type { Label } from '@/api/assignments';
import { LICENSE_INTENTS } from '@/api/threads';
import { describeError } from '@/app/errorMessage';

import styles from './LabelingPage.module.css';

// The sheet includes the seeded categories only, even when the live catalog changes.
const PLATFORM = [
  'tech_support_others_desktop',
  'tech_support_others_enterprise',
  'tech_support_reset',
  'tech_support_activation',
  'tech_support_others_app',
  'invoice_extend',
  'invoice_new',
  'inquiry',
  'free_trial_new',
  'quote_extend',
  'quote_new',
  'demo',
  'unclassified',
] as const;

// Give a translated qualifier its own line when the full name does not fit.
function categoryLabel(name: string) {
  const split = name.search(/[（(]/);
  if (split < 1) return name;
  return (
    <>
      {name.slice(0, split)}
      <span className={styles.qualifier}>{name.slice(split)}</span>
    </>
  );
}

export function Status({ status }: { status: ReviewStatus }) {
  const { t } = useTranslation();
  const colors = { unlabeled: 'default', labeled: 'blue', disputed: 'orange', reviewed: 'green' };
  return <Tag color={colors[status]}>{t(`labeling.status.${status}`)}</Tag>;
}

export function Retry({ error, retry }: { error: unknown; retry: () => void }) {
  const { t } = useTranslation();
  return (
    <Alert
      type="error"
      title={describeError(error, t)}
      action={<Button onClick={retry}>{t('labeling.retry')}</Button>}
    />
  );
}

interface LabelFormProps {
  mine?: Label | null;
  completed: boolean;
  category: (code: string) => string;
  pending: boolean;
  onEdit?: () => void;
  onSave: (label: Label) => void;
}

export function LabelForm({ mine, completed, category, pending, onEdit, onSave }: LabelFormProps) {
  const { t } = useTranslation();
  const [flag, setFlag] = useState(mine?.is_license);
  const [value, setValue] = useState(mine?.value ?? '');
  const [reason, setReason] = useState(mine?.reason ?? '');
  const unchanged =
    completed &&
    flag === mine?.is_license &&
    value === mine?.value &&
    reason.trim() === mine?.reason;
  const ready = flag !== undefined && !!value && !unchanged && !pending;
  const save = () => {
    if (ready) onSave({ is_license: flag, value, reason: reason.trim() });
  };
  return (
    <section
      className={styles.form}
      data-choosing={flag === undefined}
      aria-labelledby="mine"
      onKeyDown={(event) => {
        if (
          event.key === 'Enter' &&
          (event.ctrlKey || event.metaKey) &&
          !event.nativeEvent.isComposing
        ) {
          event.preventDefault();
          save();
        }
      }}
    >
      <header className={styles.formTitle}>
        <h2 id="mine">{t('labeling.mine')}</h2>
        <span>{t('labeling.independent')}</span>
      </header>
      <div className={styles.decision}>
        <strong>{t('labeling.flag')}</strong>
        <Radio.Group
          name="is-license"
          aria-label={t('labeling.flag')}
          className={styles.branches}
          disabled={pending}
          value={flag}
          onChange={(e) => {
            onEdit?.();
            setFlag(e.target.value as boolean);
            setValue('');
          }}
        >
          <Radio value={true} aria-label={t('labeling.yes')} aria-describedby="license-description">
            {t('labeling.yes')}
            <span aria-hidden="true">
              <KeyRound size={14} />
              {t('assignments.license')}
            </span>
            <small id="license-description">{t('labeling.licenseGuide')}</small>
          </Radio>
          <Radio
            value={false}
            aria-label={t('labeling.no')}
            aria-describedby="platform-description"
          >
            {t('labeling.no')}
            <span aria-hidden="true">
              <LayoutGrid size={14} />
              {t('assignments.platform')}
            </span>
            <small id="platform-description">{t('labeling.platformGuide')}</small>
          </Radio>
        </Radio.Group>
      </div>
      {flag !== undefined && (
        <div className={styles.subtypes}>
          <strong>{t(flag ? 'labeling.licenseSubtype' : 'labeling.platformSubtype')}</strong>
          <Radio.Group
            name="subtype"
            key={String(flag)}
            className={styles.options}
            aria-label={t('labeling.group')}
            disabled={pending}
            value={value}
            onChange={(e) => {
              onEdit?.();
              setValue(e.target.value as string);
            }}
          >
            {flag
              ? LICENSE_INTENTS.map((code) => (
                  <Radio key={code} value={code}>
                    {t(`routing.intent.${code}`)}
                  </Radio>
                ))
              : PLATFORM.map((code) => {
                  const name = category(code);
                  return (
                    <Radio key={code} value={code} aria-label={name}>
                      {categoryLabel(name)}
                    </Radio>
                  );
                })}
          </Radio.Group>
        </div>
      )}
      <div className={styles.reason}>
        <label htmlFor="label-reason">{t('labeling.reason')}</label>
        <Input.TextArea
          id="label-reason"
          value={reason}
          maxLength={MAX_REASON}
          autoSize={{ minRows: 2, maxRows: 6 }}
          placeholder={t('labeling.reasonHint')}
          disabled={pending}
          showCount
          onChange={(event) => {
            onEdit?.();
            setReason(event.target.value);
          }}
        />
      </div>
      <footer className={styles.actions}>
        <span>
          {t(
            flag === undefined
              ? 'labeling.canSkip'
              : !value
                ? 'labeling.selectSubtype'
                : unchanged
                  ? 'labeling.saved'
                  : 'labeling.shortcut',
          )}
        </span>
        <Button
          type="primary"
          disabled={!ready}
          loading={pending}
          icon={<Check size={16} />}
          aria-keyshortcuts="Control+Enter Meta+Enter"
          onClick={save}
        >
          {t(completed ? 'labeling.update' : 'labeling.save')}
        </Button>
      </footer>
    </section>
  );
}
