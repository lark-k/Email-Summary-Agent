import { Button, DatePicker, Tooltip } from 'antd';
import type { Dayjs } from 'dayjs';
import dayjs from 'dayjs';
import { CalendarDays, ChevronLeft, ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { shiftDay } from '@/pages/overview/chart';

import { mondayOf } from './digestState';
import styles from './DigestPage.module.css';

interface PeriodNavigatorProps {
  unit: 'day' | 'week';
  /** The first day on screen; unknown until the first answer when the URL has none. */
  value: string | undefined;
  /** Today in the API's time zone; no later period can be picked. */
  today: string | undefined;
  onChange: (first: string) => void;
}

/** Steps through business days, or weeks from Monday to Sunday. */
export function PeriodNavigator({ unit, value, today, onChange }: PeriodNavigatorProps) {
  const { t } = useTranslation();
  const step = unit === 'day' ? 1 : 7;
  const latest = today && (unit === 'day' ? today : mondayOf(today));
  const atLatest = !value || !latest || value >= latest;
  const label = (day: Dayjs) => {
    if (unit === 'day') return day.format(t('digests.formats.picker'));
    const monday = dayjs(mondayOf(day.format('YYYY-MM-DD')));
    return t('digests.formats.weekRange', {
      start: monday.format(t('digests.formats.short')),
      end: monday.add(6, 'day').format(t('digests.formats.short')),
    });
  };

  return (
    <div className={styles.periodNav}>
      <Tooltip title={t(`digests.navigator.previous.${unit}`)}>
        <Button
          icon={<ChevronLeft size={16} />}
          aria-label={t(`digests.navigator.previous.${unit}`)}
          disabled={!value}
          onClick={() => value && onChange(shiftDay(value, -step))}
        />
      </Tooltip>
      <DatePicker
        className={styles.periodPicker}
        data-unit={unit}
        value={value ? dayjs(value) : null}
        format={label}
        onChange={(day) => {
          if (!day) return;
          const picked = day.format('YYYY-MM-DD');
          onChange(unit === 'day' ? picked : mondayOf(picked));
        }}
        disabledDate={(day) => !!today && day.format('YYYY-MM-DD') > today}
        allowClear={false}
        inputReadOnly
        suffix={<CalendarDays size={15} aria-hidden="true" />}
        aria-label={t(`digests.navigator.pick.${unit}`)}
      />
      <Tooltip title={t(`digests.navigator.next.${unit}`)}>
        <Button
          icon={<ChevronRight size={16} />}
          aria-label={t(`digests.navigator.next.${unit}`)}
          disabled={atLatest}
          onClick={() => value && onChange(shiftDay(value, step))}
        />
      </Tooltip>
    </div>
  );
}
