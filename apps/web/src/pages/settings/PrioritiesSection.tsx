import { App, Segmented } from 'antd';
import { useTranslation } from 'react-i18next';

import type { Priority } from '@/api/overview';
import { PRIORITIES } from '@/api/overview';
import { useIsAdmin } from '@/api/session';
import type { CategoryPriority } from '@/api/settings';
import { useCategoryPriorities, useUpdatePriority } from '@/api/settings';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';

import { SectionError, SectionHead, SectionLoading } from './SettingsParts';
import styles from './SettingsPage.module.css';

export function PrioritiesSection() {
  const { t } = useTranslation();
  const format = useFormat();
  const { message } = App.useApp();
  const admin = useIsAdmin();
  const priorities = useCategoryPriorities();
  const update = useUpdatePriority();

  if (!priorities.data) {
    return priorities.error ? (
      <SectionError
        error={priorities.error}
        onRetry={() => void priorities.refetch()}
        retrying={priorities.isFetching}
      />
    ) : (
      <SectionLoading cards={1} />
    );
  }

  const change = (row: CategoryPriority, priority: Priority) =>
    update.mutateAsync({ category: row.category, priority }).then(
      () =>
        void message.success(
          t('settings.priorities.saved', {
            name: row.category_name,
            priority: t(`priorities.${priority}`),
          }),
        ),
      () => undefined,
    );

  return (
    <Panel index={0} className={styles.card} aria-labelledby="settings-priorities">
      <SectionHead
        id="settings-priorities"
        title={t('settings.priorities.title')}
        hint={t('settings.priorities.hint')}
        mode="candidate"
        extra={
          <ul className={styles.priorityTotals} aria-label={t('settings.priorities.totals')}>
            {PRIORITIES.map((priority) => (
              <li key={priority} data-priority={priority}>
                <span className={styles.priorityDot} aria-hidden="true" />
                {t(`priorities.${priority}`)}
                <strong>
                  {format.number(priorities.data.filter((r) => r.priority === priority).length)}
                </strong>
              </li>
            ))}
          </ul>
        }
      />
      <ul className={styles.priorityList}>
        {priorities.data.map((row) => (
          <li key={row.category} className={styles.priorityRow}>
            <span className={styles.categoryName}>{row.category_name}</span>
            <Segmented<Priority>
              className={styles.prioritySwitch}
              value={row.priority}
              disabled={!admin}
              onChange={(priority) => void change(row, priority)}
              aria-label={t('settings.priorities.of', { name: row.category_name })}
              options={PRIORITIES.map((priority) => ({
                value: priority,
                label: (
                  <span className={styles.priorityOption} data-priority={priority}>
                    <span className={styles.priorityDot} aria-hidden="true" />
                    {t(`priorities.${priority}`)}
                  </span>
                ),
              }))}
            />
          </li>
        ))}
      </ul>
    </Panel>
  );
}
