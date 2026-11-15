import { Button, Dropdown, Tooltip } from 'antd';
import { ChevronDown, Pencil } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { AnnotationField } from '@/api/annotations';

import styles from './Annotations.module.css';

/** Opens the annotation dialog for one field. */
export function AnnotateButton({
  field,
  onClick,
}: {
  field: AnnotationField;
  onClick: () => void;
}) {
  const { t } = useTranslation();
  const label = t('annotations.correct', { field: t(`fields.${field}`) });
  return (
    <Tooltip title={label}>
      <button type="button" className={styles.pencil} aria-label={label} onClick={onClick}>
        <Pencil size={12} aria-hidden="true" />
      </button>
    </Tooltip>
  );
}

/** A menu of the fields a part of the page can correct. */
export function AnnotateMenu<F extends AnnotationField>({
  fields,
  onSelect,
  tone,
  label,
}: {
  fields: readonly F[];
  onSelect: (field: F) => void;
  tone?: 'inverse';
  /** Names what is corrected, for screen readers. */
  label: string;
}) {
  const { t } = useTranslation();
  return (
    <Dropdown
      trigger={['click']}
      placement="bottomRight"
      menu={{
        items: fields.map((field: AnnotationField) => ({
          key: field,
          label: t(`fields.${field}`),
        })),
        onClick: ({ key }) => onSelect(key as F),
      }}
    >
      <Button
        size="small"
        type="text"
        className={styles.menuButton}
        data-tone={tone}
        aria-label={label}
      >
        <Pencil size={13} aria-hidden="true" />
        {t('annotations.menu')}
        <ChevronDown size={13} aria-hidden="true" />
      </Button>
    </Dropdown>
  );
}
