import { Alert, Button, Radio, Tag } from 'antd';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { ReviewStatus } from '@/api/annotations';
import type { Label } from '@/api/assignments';
import { LICENSE_INTENTS } from '@/api/threads';
import { describeError } from '@/app/errorMessage';
import { Panel, PanelHeader } from '@/components/Panel';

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
  const unchanged = completed && flag === mine?.is_license && value === mine?.value;
  return (
    <Panel index={2} aria-labelledby="mine">
      <PanelHeader id="mine" title={t('labeling.mine')} />
      <div className={styles.form}>
        <div className={styles.flag}>
          <strong>{t('labeling.flag')}</strong>
          <Radio.Group
            name="is-license"
            aria-label={t('labeling.flag')}
            disabled={pending}
            value={flag}
            onChange={(e) => {
              onEdit?.();
              setFlag(e.target.value as boolean);
              setValue('');
            }}
          >
            <Radio value={true}>{t('labeling.yes')}</Radio>
            <Radio value={false}>{t('labeling.no')}</Radio>
          </Radio.Group>
        </div>
        {flag !== undefined && (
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
              : PLATFORM.map((code) => (
                  <Radio key={code} value={code}>
                    {category(code)}
                  </Radio>
                ))}
          </Radio.Group>
        )}
        <Button
          type="primary"
          disabled={flag === undefined || !value || unchanged}
          loading={pending}
          onClick={() => {
            if (flag !== undefined) onSave({ is_license: flag, value, reason: mine?.reason ?? '' });
          }}
        >
          {t(completed ? 'labeling.update' : 'labeling.save')}
        </Button>
      </div>
    </Panel>
  );
}
