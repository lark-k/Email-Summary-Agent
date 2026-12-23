import { Alert, Button, Segmented, Tag } from 'antd';
import { KeyRound, Layers3 } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { BusinessLine } from '@/api/annotations';
import type { Availability, Counts } from '@/api/datasets';
import { describeError } from '@/app/errorMessage';

import styles from './Datasets.module.css';

export function LineSwitch({
  line,
  onChange,
}: {
  line: BusinessLine;
  onChange: (line: BusinessLine) => void;
}) {
  const { t } = useTranslation();
  return (
    <Segmented<BusinessLine>
      aria-label={t('datasets.line')}
      value={line}
      onChange={onChange}
      className={styles.line}
      options={[
        { value: 'platform', icon: <Layers3 size={15} />, label: t('datasets.platform') },
        { value: 'license', icon: <KeyRound size={15} />, label: t('datasets.license') },
      ]}
    />
  );
}

export function SplitBar({ counts }: { counts: Counts }) {
  const total = counts.train + counts.eval;
  return (
    <span className={styles.split} aria-hidden="true" data-empty={!total}>
      <span style={{ width: `${total ? (100 * counts.train) / total : 0}%` }} />
    </span>
  );
}

export function TextStatus({ value }: { value: Availability }) {
  const { t } = useTranslation();
  return (
    <Tag color={value === 'available' ? 'success' : value === 'missing' ? 'default' : 'warning'}>
      {t(`datasets.availability.${value}`)}
    </Tag>
  );
}

export function LoadError({ error, retry }: { error: unknown; retry: () => void }) {
  const { t } = useTranslation();
  return (
    <Alert
      type="error"
      showIcon
      title={describeError(error, t)}
      action={
        <Button size="small" onClick={() => retry()}>
          {t('labeling.retry')}
        </Button>
      }
    />
  );
}
