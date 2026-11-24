import { Table, Tooltip } from 'antd';
import type { TableColumnsType, TableProps } from 'antd';
import dayjs from 'dayjs';
import { Flag, Inbox, MessagesSquare, SearchX } from 'lucide-react';
import type { CSSProperties, MouseEvent, ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation, useNavigate } from 'react-router';

import type { Page } from '@/api/client';
import { useCustomers } from '@/api/customers';
import type { SortOrder, ThreadSort, ThreadSummary } from '@/api/threads';
import { PAGE_SIZES } from '@/app/urlParams';
import { CategoryScoreChart } from '@/components/CategoryScoreChart';
import {
  CategoryTag,
  ConfidenceMeter,
  CustomerTag,
  GroupTags,
  PriorityBadge,
  StatusBadge,
} from '@/components/ThreadBadges';
import { useFormat } from '@/i18n/format';
import { useCurrentLanguage } from '@/i18n/useLanguage';

import type { ListState } from './listState';
import { hueOf, initials, summaryIn } from './text';
import styles from './ThreadsPage.module.css';

interface ThreadTableProps {
  state: ListState;
  data: Page<ThreadSummary> | undefined;
  loading: boolean;
  filtered: boolean;
  onChange: (changes: Partial<ListState>) => void;
  /** Shown in place of the rows when there are none. */
  emptyAction?: ReactNode;
}

const toAnt = (order: SortOrder) => (order === 'asc' ? 'ascend' : 'descend');

export function ThreadTable({
  state,
  data,
  loading,
  filtered,
  onChange,
  emptyAction,
}: ThreadTableProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const language = useCurrentLanguage();
  const navigate = useNavigate();
  const location = useLocation();
  const from = { from: `${location.pathname}${location.search}` };
  const customers = useCustomers();
  const keyCustomers = new Set(customers.data?.filter((c) => c.key_customer).map((c) => c.id));

  const sortOrder = (key: ThreadSort) => (state.sort === key ? toAnt(state.order) : null);

  const columns: TableColumnsType<ThreadSummary> = [
    {
      key: 'thread',
      title: t('threads.columns.thread'),
      render: (_, thread) => {
        const summary = summaryIn(thread, language);
        return (
          <div className={styles.threadCell}>
            <span
              className={styles.avatar}
              style={{ '--hue': hueOf(thread.customer) } as CSSProperties}
              aria-hidden="true"
            >
              {initials(thread.customer)}
            </span>
            <span className={styles.threadText}>
              <Link to={`/threads/${thread.id}`} state={from} className={styles.subject}>
                {thread.subject || t('threads.noSubject')}
              </Link>
              <span className={styles.threadMeta}>
                <span className={styles.customer}>
                  {thread.customer ?? t('threads.unknownCustomer')}
                </span>
                <span className={styles.count}>
                  <MessagesSquare size={12} aria-hidden="true" />
                  {t('threads.messageCount', { count: thread.message_count })}
                </span>
              </span>
              {summary && <span className={styles.summary}>{summary}</span>}
            </span>
          </div>
        );
      },
    },
    {
      key: 'assignment',
      title: t('threads.columns.customer'),
      width: 170,
      render: (_, thread) => {
        const id = thread.assignment.customer?.id;
        return (
          <CustomerTag
            assignment={thread.assignment}
            keyCustomer={id !== undefined && keyCustomers.has(id)}
          />
        );
      },
    },
    {
      key: 'category',
      title: t('threads.columns.category'),
      width: 190,
      render: (_, thread) => (
        <div className={styles.categoryCell}>
          <CategoryTag
            code={thread.category}
            name={thread.category_name}
            pending={thread.pending}
          />
          {!!thread.category_scores?.length && thread.needs_review && (
            <Tooltip title={t('threads.needsReview')}>
              <Flag size={13} className={styles.reviewFlag} aria-label={t('threads.needsReview')} />
            </Tooltip>
          )}
        </div>
      ),
    },
    {
      key: 'priority',
      title: t('threads.columns.priority'),
      width: 116,
      sorter: true,
      sortOrder: sortOrder('priority'),
      sortDirections: ['descend', 'ascend'],
      render: (_, thread) => <PriorityBadge priority={thread.priority} />,
    },
    {
      key: 'status',
      title: t('threads.columns.status'),
      width: 128,
      render: (_, thread) => <StatusBadge status={thread.status} />,
    },
    {
      key: 'confidence',
      title: <span title={t('threads.sortScoresByConfidence')}>{t('threads.categoryScores')}</span>,
      width: 215,
      sorter: true,
      sortOrder: sortOrder('confidence'),
      sortDirections: ['ascend', 'descend'],
      render: (_, thread) =>
        thread.category_scores?.length ? (
          <CategoryScoreChart scores={thread.category_scores} />
        ) : (
          <div>
            <ConfidenceMeter value={thread.confidence} review={thread.needs_review} />
            {thread.confidence !== null && (
              <span className={styles.confidenceOnly}>{t('threads.confidenceOnly')}</span>
            )}
          </div>
        ),
    },
    {
      key: 'groups',
      title: t('threads.columns.groups'),
      width: 170,
      render: (_, thread) => <GroupTags groups={thread.groups} />,
    },
    {
      key: 'last_customer_message_at',
      title: t('threads.columns.lastCustomerMail'),
      width: 150,
      sorter: true,
      sortOrder: sortOrder('last_customer_message_at'),
      sortDirections: ['descend', 'ascend'],
      render: (_, thread) => {
        if (!thread.last_customer_message_at) return <span className={styles.muted}>–</span>;
        const at = dayjs(thread.last_customer_message_at);
        return (
          <Tooltip title={at.format(t('threads.formats.full'))}>
            <span className={styles.when}>
              <span>{at.format(t('threads.formats.day'))}</span>
              <span className={styles.muted}>{at.format('HH:mm')}</span>
            </span>
          </Tooltip>
        );
      },
    },
  ];

  const handleChange: TableProps<ThreadSummary>['onChange'] = (pagination, _filters, sorter) => {
    const single = Array.isArray(sorter) ? sorter[0] : sorter;
    const key = single?.order ? (single.columnKey as ThreadSort) : undefined;
    const sort: Partial<ListState> = key
      ? { sort: key, order: single?.order === 'ascend' ? 'asc' : 'desc' }
      : { sort: 'last_customer_message_at', order: 'desc' };
    const pageSize = pagination.pageSize ?? state.pageSize;
    const sortChanged = sort.sort !== state.sort || sort.order !== state.order;
    onChange({
      ...sort,
      pageSize,
      page: sortChanged || pageSize !== state.pageSize ? 1 : (pagination.current ?? 1),
    });
  };

  const open = (event: MouseEvent<HTMLElement>, thread: ThreadSummary) => {
    if ((event.target as HTMLElement).closest('a, button')) return;
    void navigate(`/threads/${thread.id}`, { state: from });
  };

  return (
    <Table<ThreadSummary>
      className={styles.table}
      rowKey="id"
      columns={columns}
      dataSource={data?.items}
      loading={loading}
      onChange={handleChange}
      onRow={(thread) => ({
        onClick: (event) => open(event, thread),
        className: thread.needs_review ? `${styles.row} ${styles.reviewRow}` : styles.row,
      })}
      scroll={{ x: 1340 }}
      showSorterTooltip={false}
      pagination={{
        current: state.page,
        pageSize: state.pageSize,
        total: data?.total ?? 0,
        showSizeChanger: true,
        pageSizeOptions: PAGE_SIZES.map(String),
        showTotal: (total, [first, last]) =>
          t('threads.range', {
            first: format.number(first),
            last: format.number(last),
            total: format.number(total),
          }),
        hideOnSinglePage: false,
      }}
      locale={{
        emptyText: loading ? (
          <span className={styles.loadingRows} />
        ) : (
          <div className={styles.empty}>
            <span className={styles.emptyIcon} aria-hidden="true">
              {filtered ? <SearchX size={22} /> : <Inbox size={22} />}
            </span>
            <strong>
              {t(
                state.q.trim()
                  ? 'threads.empty.searched'
                  : filtered
                    ? 'threads.empty.filtered'
                    : 'threads.empty.title',
              )}
            </strong>
            <p>
              {t(
                state.q.trim()
                  ? 'threads.empty.searchedHint'
                  : filtered
                    ? 'threads.empty.filteredHint'
                    : 'threads.empty.hint',
              )}
            </p>
            {emptyAction}
          </div>
        ),
      }}
    />
  );
}
