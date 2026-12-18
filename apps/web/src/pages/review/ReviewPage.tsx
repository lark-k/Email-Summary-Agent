import { Button, Segmented, Select, Table, Tooltip } from 'antd';
import type { TableColumnsType } from 'antd';
import dayjs from 'dayjs';
import type { LucideIcon } from 'lucide-react';
import {
  ArrowRight,
  CircleHelp,
  CloudOff,
  FileWarning,
  Gauge,
  KeyRound,
  Layers,
  Megaphone,
  MessagesSquare,
  PenLine,
  PartyPopper,
  Scale,
  SearchX,
  ShieldBan,
  Users,
  UserX,
} from 'lucide-react';
import type { CSSProperties, MouseEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router';

import type { QueueReason, ReviewItem } from '@/api/review';
import { QUEUE_REASONS, useReviewQueue } from '@/api/review';
import { useIsAdmin } from '@/api/session';
import { useGroups } from '@/api/settings';
import { describeError } from '@/app/errorMessage';
import { CategoryScoreChart } from '@/components/CategoryScoreChart';
import { ListEmpty, ListFilters, ListHead, ListPanel } from '@/components/ListPanel';
import listStyles from '@/components/ListPanel.module.css';
import { PageHeader } from '@/components/PageHeader';
import { paginationOf } from '@/components/pagination';
import { StatusScreen } from '@/components/StatusScreen';
import { CategoryTag, GroupTags } from '@/components/ThreadBadges';
import { useFormat } from '@/i18n/format';
import { useCategoryName } from '@/i18n/useCategoryName';
import { useCurrentLanguage } from '@/i18n/useLanguage';
import { hueOf, initials, summaryIn } from '@/pages/threads/text';
import type { DetailState } from '@/pages/threads/ThreadDetailPage';

import styles from './ReviewPage.module.css';
import type { ReviewListState } from './reviewState';
import {
  activeReviewFilters,
  NO_REVIEW_FILTERS,
  readReviewState,
  riskLevel,
  writeReviewState,
} from './reviewState';

const ALL_GROUPS = 0;
const ALL_REASONS = 'all';

const REASON_ICONS: Record<QueueReason, LucideIcon> = {
  low_confidence: Gauge,
  unclassified: CircleHelp,
  invalid_output: FileWarning,
  example_disagreement: Scale,
  possible_marketing: Megaphone,
  unknown_group: UserX,
  restricted: ShieldBan,
  license_review: KeyRound,
};

/** Threads most likely to be wrong; an admin opens one straight into the correction it needs. */
export function ReviewPage() {
  const { t } = useTranslation();
  const [search, setSearch] = useSearchParams();
  const state = readReviewState(search);
  const list = useReviewQueue(state);
  const all = useReviewQueue({ groupId: state.groupId, page: 1, pageSize: 1 }, !!state.reason);
  const groups = useGroups();
  const filtered = activeReviewFilters(state) > 0;
  const counts = list.data?.counts;
  const allTotal = state.reason ? all.data?.total : list.data?.total;

  const update = (changes: Partial<ReviewListState>) => {
    const page = 'page' in changes ? (changes.page ?? 1) : 1;
    setSearch(writeReviewState({ ...state, ...changes, page }), { replace: true });
  };
  const clear = () => update(NO_REVIEW_FILTERS);

  return (
    <>
      <PageHeader title={t('pages.review.title')} description={t('pages.review.description')} />
      <ListPanel id="review-heading">
        <ListHead
          id="review-heading"
          total={list.data?.total}
          unit={t('review.total', { count: list.data?.total ?? 0 })}
          title={t('pages.review.title')}
          hint={t(state.reason ? `review.hints.${state.reason}` : 'review.hints.all')}
          fetching={list.isFetching}
          onRefresh={() => {
            void list.refetch();
            if (state.reason) void all.refetch();
          }}
        />
        <ListFilters
          label={t('review.filters.label')}
          active={activeReviewFilters(state)}
          onClear={clear}
        >
          <div className={styles.reasonScroller}>
            <Segmented<QueueReason | typeof ALL_REASONS>
              className={styles.reasons}
              value={state.reason ?? ALL_REASONS}
              onChange={(value) => update({ reason: value === ALL_REASONS ? undefined : value })}
              aria-label={t('review.filters.reason')}
              options={[
                {
                  value: ALL_REASONS,
                  label: (
                    <ReasonOption icon={Layers} label={t('review.allReasons')} count={allTotal} />
                  ),
                },
                ...QUEUE_REASONS.map((reason) => ({
                  value: reason,
                  label: (
                    <ReasonOption
                      icon={REASON_ICONS[reason]}
                      label={t(`review.reasons.${reason}`)}
                      count={counts?.[reason]}
                    />
                  ),
                })),
              ]}
            />
          </div>
          <Select
            className={styles.groupSelect}
            value={state.groupId ?? ALL_GROUPS}
            options={[
              { value: ALL_GROUPS, label: t('overview.filters.allGroups') },
              ...(groups.data ?? []).map((group) => ({
                value: group.id,
                label: group.enabled
                  ? group.name
                  : t('overview.filters.disabledGroup', { name: group.name }),
              })),
            ]}
            onChange={(id: number) => update({ groupId: id === ALL_GROUPS ? undefined : id })}
            loading={groups.isPending}
            showSearch={{ optionFilterProp: 'label' }}
            prefix={<Users size={15} className={styles.selectIcon} aria-hidden="true" />}
            aria-label={t('overview.filters.group')}
            popupMatchSelectWidth={false}
          />
        </ListFilters>

        {list.error && !list.data ? (
          <StatusScreen
            icon={CloudOff}
            tone="danger"
            title={t('review.error')}
            description={describeError(list.error, t)}
            actions={
              <Button type="primary" loading={list.isFetching} onClick={() => void list.refetch()}>
                {t('list.retry')}
              </Button>
            }
          />
        ) : (
          <div
            className={listStyles.tableWrap}
            data-refreshing={list.isPlaceholderData || undefined}
          >
            <ReviewTable
              state={state}
              items={list.data?.items}
              total={list.data?.total ?? 0}
              loading={list.isPending}
              filtered={filtered}
              onChange={update}
              onClear={clear}
            />
          </div>
        )}
      </ListPanel>
    </>
  );
}

interface ReasonOptionProps {
  icon: LucideIcon;
  label: string;
  count: number | undefined;
}

function ReasonOption({ icon: Icon, label, count }: ReasonOptionProps) {
  const format = useFormat();
  return (
    <span className={styles.reasonOption}>
      <Icon size={14} aria-hidden="true" />
      {label}
      {count !== undefined && <span className={styles.reasonCount}>{format.number(count)}</span>}
    </span>
  );
}

interface ReviewTableProps {
  state: ReviewListState;
  items: ReviewItem[] | undefined;
  total: number;
  loading: boolean;
  filtered: boolean;
  onChange: (changes: Partial<ReviewListState>) => void;
  onClear: () => void;
}

function ReviewTable({
  state,
  items,
  total,
  loading,
  filtered,
  onChange,
  onClear,
}: ReviewTableProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const categoryName = useCategoryName();
  const language = useCurrentLanguage();
  const navigate = useNavigate();
  const location = useLocation();
  const admin = useIsAdmin();
  const from = `${location.pathname}${location.search}`;

  const open = (item: ReviewItem, annotate?: QueueReason) =>
    void navigate(`/threads/${item.id}`, { state: { from, annotate } satisfies DetailState });
  const openRow = (event: MouseEvent<HTMLElement>, item: ReviewItem) => {
    if ((event.target as HTMLElement).closest('a, button')) return;
    open(item);
  };

  const columns: TableColumnsType<ReviewItem> = [
    {
      key: 'risk',
      title: t('review.columns.risk'),
      width: 112,
      render: (_, item) => {
        const level = riskLevel(item.risk);
        return (
          <Tooltip title={t('review.riskHint')}>
            <span className={styles.risk} data-level={level}>
              <span className={styles.riskLabel}>{t(`review.risk.${level}`)}</span>
              <span className={styles.riskMeter} aria-hidden="true">
                <span style={{ width: `${Math.round(item.risk * 100)}%` }} />
              </span>
              <span className={styles.riskValue}>{format.percent(item.risk)}</span>
            </span>
          </Tooltip>
        );
      },
    },
    {
      key: 'thread',
      title: t('review.columns.thread'),
      render: (_, item) => {
        const summary = summaryIn(item, language);
        return (
          <div className={styles.threadCell}>
            <span
              className={styles.avatar}
              style={{ '--hue': hueOf(item.customer) } as CSSProperties}
              aria-hidden="true"
            >
              {initials(item.customer)}
            </span>
            <span className={styles.threadText}>
              <Link
                to={`/threads/${item.id}`}
                state={{ from } satisfies DetailState}
                className={styles.subject}
              >
                {item.subject || t('threads.noSubject')}
              </Link>
              <span className={styles.threadMeta}>
                <span className={styles.customer}>
                  {item.customer ?? t('threads.unknownCustomer')}
                </span>
                <span className={styles.count}>
                  <MessagesSquare size={12} aria-hidden="true" />
                  {t('threads.messageCount', { count: item.message_count })}
                </span>
              </span>
              {summary && <span className={styles.summary}>{summary}</span>}
            </span>
          </div>
        );
      },
    },
    {
      key: 'reasons',
      title: t('review.columns.reasons'),
      width: 230,
      render: (_, item) => (
        <ul className={styles.chips} aria-label={t('review.columns.reasons')}>
          {item.reasons.map((reason) => {
            const Icon = REASON_ICONS[reason];
            return (
              <Tooltip key={reason} title={t(`review.settle.${reason}`)}>
                <li className={styles.chip} data-reason={reason}>
                  <Icon size={12} aria-hidden="true" />
                  {t(`review.reasons.${reason}`)}
                  {reason === 'low_confidence' &&
                    !item.category_scores?.length &&
                    item.confidence !== null && (
                      <span className={styles.chipValue}>{format.percent(item.confidence)}</span>
                    )}
                </li>
              </Tooltip>
            );
          })}
        </ul>
      ),
    },
    {
      key: 'category',
      title: t('review.columns.category'),
      width: 225,
      render: (_, item) => (
        <div className={styles.categoryCell}>
          <CategoryTag
            code={item.category}
            name={categoryName(item.category, item.category_name)}
            pending={item.pending}
          />
          {!!item.category_scores?.length && (
            <CategoryScoreChart
              scores={item.category_scores}
              coordinated={item.platform?.coordinated}
            />
          )}
        </div>
      ),
    },
    {
      key: 'groups',
      title: t('review.columns.groups'),
      width: 150,
      render: (_, item) => <GroupTags groups={item.groups} />,
    },
    {
      key: 'received',
      title: t('review.columns.lastCustomerMail'),
      width: 120,
      render: (_, item) => {
        if (!item.last_customer_message_at) return <span className={styles.muted}>–</span>;
        const at = dayjs(item.last_customer_message_at);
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
    {
      key: 'actions',
      title: t('review.columns.actions'),
      width: 116,
      align: 'end',
      render: (_, item) =>
        admin ? (
          <Tooltip title={t(`review.settle.${item.reasons[0]!}`)}>
            <Button
              size="small"
              icon={<PenLine size={14} />}
              onClick={() => open(item, item.reasons[0])}
            >
              {item.reasons[0] === 'license_review' ? t('routing.review') : t('review.annotate')}
            </Button>
          </Tooltip>
        ) : (
          <Button
            size="small"
            icon={<ArrowRight size={14} />}
            iconPlacement="end"
            onClick={() => open(item)}
          >
            {t('review.view')}
          </Button>
        ),
    },
  ];

  return (
    <Table<ReviewItem>
      className={listStyles.table}
      rowKey="id"
      columns={columns}
      dataSource={items}
      loading={loading}
      scroll={{ x: 1175 }}
      onRow={(item) => ({
        onClick: (event) => openRow(event, item),
        className: `${styles.row} ${styles[riskLevel(item.risk)]}`,
      })}
      onChange={(pagination) => {
        const pageSize = pagination.pageSize ?? state.pageSize;
        onChange({ pageSize, page: pageSize !== state.pageSize ? 1 : (pagination.current ?? 1) });
      }}
      pagination={paginationOf({
        page: state.page,
        pageSize: state.pageSize,
        total,
        t,
        number: format.number,
      })}
      locale={{
        emptyText: loading ? (
          <span className={listStyles.loadingRows} />
        ) : filtered ? (
          <ListEmpty
            icon={SearchX}
            title={t('review.empty.filtered')}
            hint={t('review.empty.filteredHint')}
            action={<Button onClick={onClear}>{t('list.clearFilters')}</Button>}
          />
        ) : (
          <ListEmpty
            icon={PartyPopper}
            title={t('review.empty.title')}
            hint={t('review.empty.hint')}
            action={
              <Link to="/threads" className={styles.emptyLink}>
                <MessagesSquare size={14} aria-hidden="true" />
                {t('review.empty.action')}
              </Link>
            }
          />
        ),
      }}
    />
  );
}
