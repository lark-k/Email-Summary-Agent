import { Button, DatePicker, Input, Select } from 'antd';
import dayjs from 'dayjs';
import { CalendarRange, Flag, Search, Star, Users, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import type { CompositionEvent } from 'react';
import { useTranslation } from 'react-i18next';

import type { Priority } from '@/api/overview';
import { PRIORITIES } from '@/api/overview';
import { useGroups, useOfficialCategories } from '@/api/settings';
import type { ThreadStatus } from '@/api/threads';
import { LICENSE_INTENTS, LICENSE_STATUSES, THREAD_STATUSES } from '@/api/threads';
import { CustomerSelect } from '@/components/CustomerSelect';
import { PriorityBadge, StatusBadge } from '@/components/ThreadBadges';
import { useCategoryName } from '@/i18n/useCategoryName';

import type { Filters } from './listState';
import { activeFilters, NO_FILTERS } from './listState';
import styles from './ThreadsPage.module.css';

const ALL_GROUPS = 0;
const DAY = 'YYYY-MM-DD';

/** Search stays out of the filter row. Pinyin is kept until a character is chosen. */
export function ThreadSearch({
  value,
  onChange,
}: {
  value: string;
  onChange: (q: string) => void;
}) {
  const { t } = useTranslation();
  const composing = useRef(false);
  const [draft, setDraft] = useState(value);

  useEffect(() => {
    if (!composing.current) setDraft(value);
  }, [value]);

  const commit = (next: string) => {
    setDraft(next);
    if (next !== value) onChange(next);
  };

  return (
    <Input
      className={styles.search}
      value={draft}
      allowClear
      maxLength={200}
      placeholder={t('threads.filters.search')}
      aria-label={t('threads.filters.search')}
      prefix={<Search size={15} className={styles.selectIcon} aria-hidden="true" />}
      onCompositionStart={() => {
        composing.current = true;
      }}
      onCompositionEnd={(event: CompositionEvent<HTMLInputElement>) => {
        composing.current = false;
        commit(event.currentTarget.value);
      }}
      onChange={(event) => {
        const next = event.target.value;
        if (composing.current) {
          setDraft(next);
          return;
        }
        commit(next);
      }}
    />
  );
}

interface ThreadFiltersProps {
  value: Filters;
  onChange: (changes: Partial<Filters>) => void;
}

export function ThreadFilters({ value, onChange }: ThreadFiltersProps) {
  const { t } = useTranslation();
  const groups = useGroups();
  const categories = useOfficialCategories();
  const categoryName = useCategoryName();
  const active = activeFilters(value);

  const groupOptions = [
    { value: ALL_GROUPS, label: t('overview.filters.allGroups') },
    ...(groups.data ?? []).map((group) => ({
      value: group.id,
      label: group.enabled ? group.name : t('overview.filters.disabledGroup', { name: group.name }),
    })),
  ];

  return (
    <div className={styles.filters} role="search" aria-label={t('threads.filters.label')}>
      <Select
        className={styles.groupSelect}
        value={value.groupId ?? ALL_GROUPS}
        options={groupOptions}
        onChange={(id: number) => onChange({ groupId: id === ALL_GROUPS ? undefined : id })}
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
      <button
        type="button"
        className={styles.toggle}
        data-key
        aria-pressed={value.keyCustomers}
        onClick={() => onChange({ keyCustomers: !value.keyCustomers })}
      >
        <Star size={14} aria-hidden="true" />
        {t('threads.filters.keyCustomers')}
      </button>
      <DatePicker.RangePicker
        className={styles.range}
        value={[
          value.dateFrom ? dayjs(value.dateFrom) : null,
          value.dateTo ? dayjs(value.dateTo) : null,
        ]}
        onChange={(range) =>
          onChange({
            dateFrom: range?.[0]?.format(DAY) ?? undefined,
            dateTo: range?.[1]?.format(DAY) ?? undefined,
          })
        }
        allowEmpty={[true, true]}
        placeholder={[t('threads.filters.from'), t('threads.filters.to')]}
        suffix={<CalendarRange size={15} aria-hidden="true" />}
        aria-label={t('threads.filters.dates')}
      />
      <Select<string[]>
        mode="multiple"
        className={styles.categorySelect}
        value={value.categories}
        options={(categories.data ?? []).map((c) => ({
          value: c.code,
          label: categoryName(c.code, c.name),
        }))}
        onChange={(codes) => onChange({ categories: codes })}
        loading={categories.isPending}
        placeholder={t('threads.filters.category')}
        aria-label={t('threads.filters.category')}
        maxTagCount="responsive"
        allowClear
        showSearch={{ optionFilterProp: 'label' }}
        popupMatchSelectWidth={false}
      />
      <Select
        className={styles.categorySelect}
        value={value.licenseIntent}
        options={LICENSE_INTENTS.map((code) => ({
          value: code,
          label: t(`routing.intent.${code}`),
        }))}
        onChange={(licenseIntent) => onChange({ licenseIntent })}
        placeholder={t('routing.intentLabel')}
        aria-label={t('routing.intentLabel')}
        allowClear
        showSearch={false}
      />
      <Select
        className={styles.categorySelect}
        value={value.licenseStatus}
        options={LICENSE_STATUSES.map((code) => ({
          value: code,
          label: t(`routing.status.${code}`),
        }))}
        onChange={(licenseStatus) => onChange({ licenseStatus })}
        placeholder={t('routing.statusLabel')}
        aria-label={t('routing.statusLabel')}
        allowClear
        showSearch={false}
      />
      <Select<Priority[]>
        mode="multiple"
        className={styles.smallSelect}
        value={value.priorities}
        options={PRIORITIES.map((p) => ({ value: p, label: t(`priorities.${p}`) }))}
        optionRender={(option) => <PriorityBadge priority={option.value as Priority} />}
        onChange={(priorities) => onChange({ priorities })}
        placeholder={t('threads.filters.priority')}
        aria-label={t('threads.filters.priority')}
        maxTagCount="responsive"
        allowClear
        showSearch={false}
      />
      <Select<ThreadStatus[]>
        mode="multiple"
        className={styles.smallSelect}
        value={value.statuses}
        options={THREAD_STATUSES.map((s) => ({ value: s, label: t(`statuses.${s}`) }))}
        optionRender={(option) => <StatusBadge status={option.value as ThreadStatus} />}
        onChange={(statuses) => onChange({ statuses })}
        placeholder={t('threads.filters.status')}
        aria-label={t('threads.filters.status')}
        maxTagCount="responsive"
        allowClear
        showSearch={false}
        popupMatchSelectWidth={false}
      />
      <button
        type="button"
        className={styles.toggle}
        aria-pressed={value.needsReview}
        onClick={() => onChange({ needsReview: !value.needsReview })}
      >
        <Flag size={14} aria-hidden="true" />
        {t('threads.filters.needsReview')}
      </button>
      {active > 0 && (
        <Button
          type="text"
          className={styles.clear}
          icon={<X size={14} />}
          onClick={() => onChange(NO_FILTERS)}
        >
          {t('threads.filters.clear', { count: active })}
        </Button>
      )}
    </div>
  );
}
