import { App, Segmented, Table, Tooltip } from 'antd';
import type { TableColumnsType } from 'antd';
import dayjs from 'dayjs';
import { BookOpen, Eye, EyeOff, SearchX } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { ManagedExample } from '@/api/examples';
import { useExamples, useSetExampleEnabled } from '@/api/examples';
import { DEFAULT_PAGE_SIZE } from '@/app/urlParams';
import { AdminButton } from '@/components/AdminButton';
import { ListEmpty } from '@/components/ListPanel';
import listStyles from '@/components/ListPanel.module.css';
import { paginationOf } from '@/components/pagination';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';
import settingsStyles from '@/pages/settings/SettingsPage.module.css';
import { SectionError, SectionHead, SectionLoading } from '@/pages/settings/SettingsParts';
import { useValueLabel } from '@/pages/threads/useValueLabel';

import styles from './OptimizationPage.module.css';

type Filter = 'all' | 'enabled' | 'disabled';
const FILTERS: readonly Filter[] = ['all', 'enabled', 'disabled'];

/** Reference examples; disabling one keeps it out of the next candidate only. */
export function ExamplesSection() {
  const { t } = useTranslation();
  const [filter, setFilter] = useState<Filter>('all');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const list = useExamples({
    enabled: filter === 'all' ? undefined : filter === 'enabled',
    page,
    pageSize,
  });

  if (!list.data) {
    return list.error ? (
      <SectionError
        error={list.error}
        onRetry={() => void list.refetch()}
        retrying={list.isFetching}
      />
    ) : (
      <SectionLoading cards={1} />
    );
  }

  return (
    <Panel index={0} className={settingsStyles.tableCard} aria-labelledby="optimization-examples">
      <SectionHead
        id="optimization-examples"
        title={t('optimization.examples.title', { count: list.data.total })}
        hint={t('optimization.examples.hint')}
        mode="candidate"
      />
      <div className={styles.toolbar}>
        <Segmented<Filter>
          size="small"
          value={filter}
          onChange={(value) => {
            setFilter(value);
            setPage(1);
          }}
          aria-label={t('optimization.examples.filter')}
          options={FILTERS.map((value) => ({
            value,
            label: t(`optimization.examples.filters.${value}`),
          }))}
        />
      </div>
      {list.data.total === 0 ? (
        filter === 'all' ? (
          <ListEmpty
            icon={BookOpen}
            title={t('optimization.examples.empty')}
            hint={t('optimization.examples.emptyHint')}
          />
        ) : (
          <ListEmpty
            icon={SearchX}
            title={t('optimization.examples.emptyFiltered')}
            hint={t('optimization.examples.emptyFilteredHint')}
          />
        )
      ) : (
        <ExampleTable
          items={list.data.items}
          total={list.data.total}
          page={page}
          pageSize={pageSize}
          refreshing={list.isPlaceholderData}
          onPage={(next, size) => {
            setPage(size !== pageSize ? 1 : next);
            setPageSize(size);
          }}
        />
      )}
    </Panel>
  );
}

interface ExampleTableProps {
  items: ManagedExample[];
  total: number;
  page: number;
  pageSize: number;
  refreshing: boolean;
  onPage: (page: number, pageSize: number) => void;
}

function ExampleTable({ items, total, page, pageSize, refreshing, onPage }: ExampleTableProps) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const format = useFormat();
  const label = useValueLabel();
  const toggle = useSetExampleEnabled();

  const setEnabled = (item: ManagedExample, enabled: boolean) =>
    toggle.mutateAsync({ id: item.id, enabled }).then(
      () =>
        void message.success(
          t(enabled ? 'optimization.examples.enabled' : 'optimization.examples.disabled'),
        ),
      () => undefined,
    );

  const columns: TableColumnsType<ManagedExample> = [
    {
      key: 'example',
      title: t('optimization.examples.columns.example'),
      render: (_, item) => (
        <span className={styles.exampleCell}>
          <span className={styles.exampleHead}>
            <span className={styles.categoryTag}>{label('category', item.category)}</span>
            <Link to={`/threads/${item.thread_id}`} className={styles.exampleSubject}>
              {item.subject || t('threads.noSubject')}
            </Link>
          </span>
          <span className={styles.exampleText}>{item.text}</span>
        </span>
      ),
    },
    {
      key: 'sets',
      title: t('optimization.examples.columns.sets'),
      width: 170,
      render: (_, item) => (
        <span className={styles.sets}>
          {item.in_active && (
            <span className={styles.setTag} data-set="active">
              {t('optimization.examples.sets.active')}
            </span>
          )}
          {item.in_candidate && (
            <span className={styles.setTag} data-set="candidate">
              {t('optimization.examples.sets.candidate')}
            </span>
          )}
          {!item.in_active && !item.in_candidate && (
            <span className={settingsStyles.muted}>{t('optimization.examples.sets.none')}</span>
          )}
        </span>
      ),
    },
    {
      key: 'status',
      title: t('optimization.examples.columns.status'),
      width: 130,
      render: (_, item) =>
        item.disabled_at ? (
          <Tooltip title={dayjs(item.disabled_at).format(t('threads.formats.full'))}>
            <span className={styles.status} data-status="rejected">
              {t('optimization.examples.statuses.disabled')}
            </span>
          </Tooltip>
        ) : (
          <span className={styles.status} data-status="accepted">
            {t('optimization.examples.statuses.enabled')}
          </span>
        ),
    },
    {
      key: 'actions',
      title: t('settings.columns.actions'),
      width: 120,
      align: 'end',
      render: (_, item) => {
        const enabled = item.disabled_at === null;
        return (
          <AdminButton
            size="small"
            danger={enabled}
            icon={enabled ? <EyeOff size={13} /> : <Eye size={13} />}
            loading={toggle.isPending && toggle.variables.id === item.id}
            onClick={() => void setEnabled(item, !enabled)}
          >
            {t(enabled ? 'optimization.examples.disable' : 'optimization.examples.enable')}
          </AdminButton>
        );
      },
    },
  ];

  return (
    <div className={listStyles.tableWrap} data-refreshing={refreshing || undefined}>
      <Table<ManagedExample>
        className={listStyles.table}
        rowKey="id"
        columns={columns}
        dataSource={items}
        rowClassName={(item) => (item.disabled_at ? (settingsStyles.mutedRow ?? '') : '')}
        scroll={{ x: 820 }}
        onChange={(pagination) => onPage(pagination.current ?? 1, pagination.pageSize ?? pageSize)}
        pagination={paginationOf({ page, pageSize, total, t, number: format.number })}
      />
    </div>
  );
}
