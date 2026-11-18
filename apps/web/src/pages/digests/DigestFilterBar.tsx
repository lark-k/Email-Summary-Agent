import { Button, Select } from 'antd';
import { Layers, Users, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { Priority } from '@/api/overview';
import { PRIORITIES } from '@/api/overview';
import { useGroups, useOfficialCategories } from '@/api/settings';
import { CustomerSelect } from '@/components/CustomerSelect';
import { PriorityBadge } from '@/components/ThreadBadges';

import type { DigestFilters } from './digestState';
import { activeDigestFilters, NO_DIGEST_FILTERS } from './digestState';
import styles from './DigestPage.module.css';

const ALL = 0;
const ALL_CATEGORIES = '';

interface DigestFilterBarProps {
  value: DigestFilters;
  onChange: (changes: Partial<DigestFilters>) => void;
}

export function DigestFilterBar({ value, onChange }: DigestFilterBarProps) {
  const { t } = useTranslation();
  const groups = useGroups();
  const categories = useOfficialCategories();
  const active = activeDigestFilters(value);

  return (
    <div className={styles.filters} role="search" aria-label={t('digests.filters.label')}>
      <Select
        className={styles.groupSelect}
        value={value.groupId ?? ALL}
        options={[
          { value: ALL, label: t('overview.filters.allGroups') },
          ...(groups.data ?? []).map((group) => ({
            value: group.id,
            label: group.enabled
              ? group.name
              : t('overview.filters.disabledGroup', { name: group.name }),
          })),
        ]}
        onChange={(id: number) => onChange({ groupId: id === ALL ? undefined : id })}
        loading={groups.isPending}
        showSearch={{ optionFilterProp: 'label' }}
        prefix={<Users size={15} className={styles.selectIcon} aria-hidden="true" />}
        aria-label={t('overview.filters.group')}
        popupMatchSelectWidth={false}
      />
      <CustomerSelect
        className={styles.groupSelect}
        iconClassName={styles.selectIcon}
        value={value.customer}
        onChange={(customer) => onChange({ customer })}
      />
      <Select
        className={styles.categorySelect}
        value={value.category ?? ALL_CATEGORIES}
        options={[
          { value: ALL_CATEGORIES, label: t('digests.filters.allCategories') },
          ...(categories.data ?? []).map((c) => ({ value: c.code, label: c.name })),
        ]}
        onChange={(code: string) => onChange({ category: code || undefined })}
        loading={categories.isPending}
        showSearch={{ optionFilterProp: 'label' }}
        prefix={<Layers size={15} className={styles.selectIcon} aria-hidden="true" />}
        aria-label={t('digests.filters.category')}
        popupMatchSelectWidth={false}
      />
      <Select<Priority[]>
        mode="multiple"
        className={styles.prioritySelect}
        value={value.priorities}
        options={PRIORITIES.map((p) => ({ value: p, label: t(`priorities.${p}`) }))}
        optionRender={(option) => <PriorityBadge priority={option.value as Priority} />}
        onChange={(priorities) => onChange({ priorities })}
        placeholder={t('digests.filters.priority')}
        aria-label={t('digests.filters.priority')}
        maxTagCount="responsive"
        allowClear
        showSearch={false}
      />
      {active > 0 && (
        <Button
          type="text"
          className={styles.clear}
          icon={<X size={14} />}
          onClick={() => onChange(NO_DIGEST_FILTERS)}
        >
          {t('list.clear', { count: active })}
        </Button>
      )}
    </div>
  );
}
