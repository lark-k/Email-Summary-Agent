import { Button, DatePicker, Select, Tooltip } from 'antd';
import dayjs from 'dayjs';
import { CalendarDays, ChevronLeft, ChevronRight, Star, Users } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { CustomerFilter } from '@/api/overview';
import { useGroups } from '@/api/settings';
import { CustomerSelect } from '@/components/CustomerSelect';

import { shiftDay } from './chart';
import styles from './OverviewPage.module.css';

const ALL_GROUPS = 0;

interface OverviewFiltersProps {
  /** The day on screen; unknown until the first answer when the URL has none. */
  date: string | undefined;
  /** Today in the API's time zone; later days cannot be picked. */
  today: string | undefined;
  groupId: number | undefined;
  customer: CustomerFilter | undefined;
  keyCustomers: boolean;
  onDateChange: (date: string) => void;
  onGroupChange: (groupId: number | undefined) => void;
  onCustomerChange: (customer: CustomerFilter | undefined) => void;
  onKeyCustomersChange: (keyCustomers: boolean) => void;
}

export function OverviewFilters({
  date,
  today,
  groupId,
  customer,
  keyCustomers,
  onDateChange,
  onGroupChange,
  onCustomerChange,
  onKeyCustomersChange,
}: OverviewFiltersProps) {
  const { t } = useTranslation();
  const groups = useGroups();
  const atToday = !date || !today || date >= today;

  const options = [
    { value: ALL_GROUPS, label: t('overview.filters.allGroups') },
    ...(groups.data ?? []).map((group) => ({
      value: group.id,
      label: group.enabled ? group.name : t('overview.filters.disabledGroup', { name: group.name }),
    })),
  ];

  return (
    <div className={styles.filters}>
      <Select
        className={styles.groupSelect}
        value={groupId ?? ALL_GROUPS}
        options={options}
        onChange={(value: number) => onGroupChange(value === ALL_GROUPS ? undefined : value)}
        loading={groups.isPending}
        showSearch={{ optionFilterProp: 'label' }}
        prefix={<Users size={15} className={styles.selectIcon} aria-hidden="true" />}
        aria-label={t('overview.filters.group')}
        popupMatchSelectWidth={false}
      />
      <CustomerSelect
        className={styles.groupSelect}
        iconClassName={styles.selectIcon}
        value={customer}
        onChange={onCustomerChange}
      />
      <button
        type="button"
        className={styles.keyToggle}
        aria-pressed={keyCustomers}
        onClick={() => onKeyCustomersChange(!keyCustomers)}
      >
        <Star size={14} aria-hidden="true" />
        {t('overview.filters.keyCustomers')}
      </button>
      <div className={styles.dateNav}>
        <Tooltip title={t('overview.filters.previousDay')}>
          <Button
            icon={<ChevronLeft size={16} />}
            aria-label={t('overview.filters.previousDay')}
            disabled={!date}
            onClick={() => date && onDateChange(shiftDay(date, -1))}
          />
        </Tooltip>
        <DatePicker
          className={styles.datePicker}
          value={date ? dayjs(date) : null}
          onChange={(value) => value && onDateChange(value.format('YYYY-MM-DD'))}
          disabledDate={(day) => !!today && day.format('YYYY-MM-DD') > today}
          allowClear={false}
          suffix={<CalendarDays size={15} aria-hidden="true" />}
          aria-label={t('overview.filters.date')}
        />
        <Tooltip title={t('overview.filters.nextDay')}>
          <Button
            icon={<ChevronRight size={16} />}
            aria-label={t('overview.filters.nextDay')}
            disabled={atToday}
            onClick={() => date && onDateChange(shiftDay(date, 1))}
          />
        </Tooltip>
      </div>
      <Button disabled={atToday} onClick={() => today && onDateChange(today)}>
        {t('overview.filters.today')}
      </Button>
    </div>
  );
}
