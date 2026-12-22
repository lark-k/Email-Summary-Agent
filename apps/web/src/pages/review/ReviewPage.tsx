import { Button, Segmented, Select, Table, Tooltip } from 'antd';
import type { TableColumnsType } from 'antd';
import dayjs from 'dayjs';
import type { LucideIcon } from 'lucide-react';
import {
  ArrowRight,
  ClipboardCheck,
  CircleHelp,
  CloudOff,
  FileWarning,
  Gauge,
  KeyRound,
  Layers,
  ListChecks,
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
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router';

import type { QueueReason, QueueView, ReviewItem, ReviewPage as QueuePage } from '@/api/review';
import { QUEUE_VIEWS, useReviewQueue } from '@/api/review';
import { useIsAdmin } from '@/api/session';
import { useGroups } from '@/api/settings';
import { describeError } from '@/app/errorMessage';
import { CategoryScoreChart } from '@/components/CategoryScoreChart';
import { ListEmpty, ListFilters, ListHead, ListPanel } from '@/components/ListPanel';
import listStyles from '@/components/ListPanel.module.css';
import { PageHeader } from '@/components/PageHeader';
import { paginationOf } from '@/components/pagination';
import { StatusScreen } from '@/components/StatusScreen';
import { CategoryTag, GroupTags, LicenseTag } from '@/components/ThreadBadges';
import { useFormat } from '@/i18n/format';
import { useCategoryName } from '@/i18n/useCategoryName';
import { useCurrentLanguage } from '@/i18n/useLanguage';
import { hueOf, initials, summaryIn } from '@/pages/threads/text';
import type { DetailState } from '@/pages/threads/ThreadDetailPage';

import styles from './ReviewPage.module.css';
import type { ReviewListState } from './reviewState';
import {
  activeReviewFilters,
  FILTER_REASONS,
  NO_REVIEW_FILTERS,
  readReviewState,
  riskLevel,
  writeReviewState,
} from './reviewState';

const ALL_GROUPS = 0;
const REASON_OPTIONS = ['all', ...FILTER_REASONS] as const;
const VIEW_ICONS = { pending: ListChecks, license: KeyRound, quality: ClipboardCheck };

const REASON_ICONS: Record<QueueReason, LucideIcon> = {
  low_confidence: Gauge,
  unclassified: CircleHelp,
  invalid_output: FileWarning,
  example_disagreement: Scale,
  possible_marketing: Megaphone,
  unknown_group: UserX,
  restricted: ShieldBan,
  license_review: KeyRound,
  low_match_sample: ClipboardCheck,
};

type Layout = 'full' | 'compact' | 'narrow' | 'stacked';

const COLUMN_WIDTHS = {
  'zh-CN': {
    risk: 94,
    thread: 248,
    reasons: 148,
    category: 184,
    scores: 228,
    groups: 100,
    received: 110,
    actions: 124,
  },
  en: {
    risk: 94,
    thread: 248,
    reasons: 202,
    category: 236,
    scores: 280,
    groups: 100,
    received: 180,
    actions: 136,
  },
};

// The full sample label is longer than the regular reason chips in both languages.
const QUALITY_WIDTHS = {
  'zh-CN': { ...COLUMN_WIDTHS['zh-CN'], reasons: 174 },
  en: { ...COLUMN_WIDTHS.en, reasons: 238 },
};

// The sidebar can collapse independently of the viewport. Reserve space for the
// category and the three candidates before giving the subject the remaining width.
function useQueueLayout(view: QueueView) {
  const columns = (view === 'quality' ? QUALITY_WIDTHS : COLUMN_WIDTHS)[useCurrentLanguage()];
  const container = useRef<HTMLDivElement>(null);
  const [layout, setLayout] = useState<Layout>('full');
  useLayoutEffect(() => {
    const element = container.current;
    if (!element) return;
    const narrow =
      columns.risk + columns.thread + columns.category + columns.scores + columns.actions;
    const compact = narrow + columns.reasons;
    const full = compact + columns.groups + columns.received;
    const observer = new ResizeObserver(([entry]) => {
      if (!entry) return;
      const { width } = entry.contentRect;
      if (width < narrow) setLayout('stacked');
      else if (width < compact) setLayout('narrow');
      else if (width < full) setLayout('compact');
      else setLayout('full');
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [columns]);
  return { container, layout, widths: columns };
}

/** Threads most likely to be wrong; an admin opens one straight into the correction it needs. */
export function ReviewPage() {
  const { t } = useTranslation();
  const [search, setSearch] = useSearchParams();
  const state = readReviewState(search);
  const { container, layout, widths } = useQueueLayout(state.view);
  const list = useReviewQueue(state);
  const groups = useGroups();
  const filtered = activeReviewFilters(state) > 0;
  const counts = list.data?.counts;
  const viewCounts = list.data?.view_counts;
  const hint =
    state.view === 'quality'
      ? 'low_match_sample'
      : state.view === 'license'
        ? 'license_review'
        : (state.reason ?? 'all');

  // A review can remove the final item on the page while its detail is open.
  useEffect(() => {
    if (!list.data || list.isFetching || list.isPlaceholderData || list.error) return;
    const last = Math.max(1, Math.ceil(list.data.total / state.pageSize));
    if (state.page > last) {
      setSearch(writeReviewState({ ...state, page: last }), { replace: true });
    }
  }, [list.data, list.error, list.isFetching, list.isPlaceholderData, state, setSearch]);

  const update = (changes: Partial<ReviewListState>) => {
    const page = 'page' in changes ? (changes.page ?? 1) : 1;
    setSearch(writeReviewState({ ...state, ...changes, page }), { replace: true });
  };
  const clear = () => update(NO_REVIEW_FILTERS);
  const reasonFilter = {
    value: state.reason ?? 'all',
    onChange: (value: (typeof REASON_OPTIONS)[number]) =>
      update({ reason: value === 'all' ? undefined : value }),
    'aria-label': t('review.filters.reason'),
    options: REASON_OPTIONS.map((reason) => ({
      value: reason,
      label:
        reason === 'all' ? (
          <ReasonOption
            icon={Layers}
            label={t('review.allReasons')}
            count={viewCounts?.[state.view]}
          />
        ) : (
          <ReasonOption
            icon={REASON_ICONS[reason]}
            label={t(`review.reasons.${reason}`)}
            count={counts?.[reason]}
          />
        ),
    })),
  } as const;

  return (
    <>
      <PageHeader title={t('pages.review.title')} description={t('pages.review.description')} />
      <ListPanel id="review-heading">
        <div ref={container} className={styles.queue}>
          <ListHead
            id="review-heading"
            total={list.data?.total}
            unit={t(`review.total.${state.view}`, { count: list.data?.total ?? 0 })}
            title={t('pages.review.title')}
            hint={t(`review.hints.${hint}`)}
            fetching={list.isFetching}
            onRefresh={() => void list.refetch()}
          />
          <ListFilters
            label={t('review.filters.label')}
            active={activeReviewFilters(state)}
            onClear={clear}
          >
            <Segmented<QueueView>
              className={styles.views}
              aria-label={t('review.filters.view')}
              value={state.view}
              onChange={(view) =>
                update({ view, reason: view === 'quality' ? undefined : state.reason })
              }
              options={QUEUE_VIEWS.map((view) => ({
                value: view,
                label: (
                  <ReasonOption
                    icon={VIEW_ICONS[view]}
                    label={t(`review.views.${view}`)}
                    count={viewCounts?.[view]}
                  />
                ),
              }))}
            />
            <p className={styles.breakdown} aria-live="polite">
              {list.data && <ReviewBreakdown page={list.data} state={state} />}
            </p>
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
            {state.view !== 'quality' &&
              (layout === 'narrow' || layout === 'stacked' ? (
                <Select className={styles.reasonSelect} virtual={false} {...reasonFilter} />
              ) : (
                <div className={styles.reasonScroller}>
                  <Segmented
                    className={layout === 'compact' ? styles.compactFilters : styles.reasons}
                    {...reasonFilter}
                  />
                </div>
              ))}
          </ListFilters>

          {list.error && !list.data ? (
            <StatusScreen
              icon={CloudOff}
              tone="danger"
              title={t('review.error')}
              description={describeError(list.error, t)}
              actions={
                <Button
                  type="primary"
                  loading={list.isFetching}
                  onClick={() => void list.refetch()}
                >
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
                layout={layout}
                widths={widths}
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
        </div>
      </ListPanel>
    </>
  );
}

function ReviewBreakdown({ page, state }: { page: QueuePage; state: ReviewListState }) {
  const { t } = useTranslation();
  const { number } = useFormat();
  const { pending, license, quality } = page.view_counts;
  const both = page.license_with_other_review;
  // Marketing and group checks have their own actions, separate from category review.
  const review =
    page.counts.possible_marketing || page.counts.unknown_group
      ? t('review.breakdown.general')
      : t('review.breakdown.category');
  const summary = t(`review.breakdown.${state.view}`, {
    review,
    pending: number(pending),
    license: number(license),
    quality: number(quality),
    total: number(pending + quality),
    reviewOnly: number(pending - license),
    licenseOnly: number(license - both),
    both: number(both),
  });
  return state.reason ? t('review.breakdown.beforeFilter', { summary }) : summary;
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
      <span className={styles.reasonCount}>{count === undefined ? '–' : format.number(count)}</span>
    </span>
  );
}

function ReviewReasons({ item }: { item: ReviewItem }) {
  const { t } = useTranslation();
  const format = useFormat();
  return (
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
  );
}

interface ReviewTableProps {
  layout: Layout;
  widths: (typeof COLUMN_WIDTHS)[keyof typeof COLUMN_WIDTHS];
  state: ReviewListState;
  items: ReviewItem[] | undefined;
  total: number;
  loading: boolean;
  filtered: boolean;
  onChange: (changes: Partial<ReviewListState>) => void;
  onClear: () => void;
}

function ReviewTable({
  layout,
  widths,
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
  const compact = layout !== 'full';
  const stacked = layout === 'stacked';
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

  const received = (item: ReviewItem) => {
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
  };

  const columns: TableColumnsType<ReviewItem> = [
    {
      key: 'risk',
      className: styles.riskColumn,
      title: t('review.columns.risk'),
      width: widths.risk,
      render: (_, item) => {
        if (item.risk === null) {
          const label = t('review.riskUnavailable');
          return (
            <Tooltip title={label} trigger={['hover', 'focus']}>
              <span className={styles.muted} role="img" aria-label={label} tabIndex={0}>
                —
              </span>
            </Tooltip>
          );
        }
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
      className: styles.threadColumn,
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
                title={item.subject ?? undefined}
              >
                {item.subject || t('threads.noSubject')}
              </Link>
              <span className={styles.threadMeta}>
                <span className={styles.customer} title={item.customer ?? undefined}>
                  {item.customer ?? t('threads.unknownCustomer')}
                </span>
                <span className={styles.count}>
                  <MessagesSquare size={12} aria-hidden="true" />
                  {t('threads.messageCount', { count: item.message_count })}
                </span>
              </span>
              {summary && (
                <span className={styles.summary} title={summary}>
                  {summary}
                </span>
              )}
              {compact && (
                <span className={styles.threadDetails}>
                  <GroupTags groups={item.groups} max={1} />
                  {received(item)}
                </span>
              )}
            </span>
          </div>
        );
      },
    },
    {
      key: 'reasons',
      className: styles.reasonsColumn,
      title: t('review.columns.reasons'),
      width: widths.reasons,
      hidden: layout === 'narrow',
      render: (_, item) => <ReviewReasons item={item} />,
    },
    {
      key: 'category',
      className: styles.categoryColumn,
      title: t('review.columns.category'),
      width: widths.category,
      render: (_, item) => (
        <div className={styles.categoryCell}>
          <CategoryTag
            code={item.category}
            name={categoryName(item.category, item.category_name)}
            pending={item.pending}
          />
          {item.license && <LicenseTag info={item.license} compact />}
          {layout === 'narrow' && <ReviewReasons item={item} />}
        </div>
      ),
    },
    {
      key: 'scores',
      className: styles.scoresColumn,
      title: t('routing.platformScores'),
      width: widths.scores,
      render: (_, item) =>
        item.category_scores?.length ? (
          <>
            {stacked && <div className={styles.scoresTitle}>{t('routing.platformScores')}</div>}
            <CategoryScoreChart
              scores={item.category_scores}
              coordinated={item.platform?.coordinated}
            />
          </>
        ) : (
          !stacked && <span className={styles.muted}>–</span>
        ),
    },
    {
      key: 'groups',
      title: t('review.columns.groups'),
      hidden: compact,
      width: widths.groups,
      render: (_, item) => <GroupTags groups={item.groups} max={1} />,
    },
    {
      key: 'received',
      title: t('review.columns.lastCustomerMail'),
      hidden: compact,
      width: widths.received,
      render: (_, item) => received(item),
    },
    {
      key: 'actions',
      className: styles.actionsColumn,
      title: t('review.columns.actions'),
      width: widths.actions,
      align: 'end',
      render: (_, item) => {
        const reason =
          state.view === 'license'
            ? 'license_review'
            : state.reason && item.reasons.includes(state.reason)
              ? state.reason
              : item.reasons[0]!;
        return admin ? (
          <Tooltip title={t(`review.settle.${reason}`)}>
            <Button size="small" icon={<PenLine size={14} />} onClick={() => open(item, reason)}>
              {reason === 'license_review' ? t('routing.review') : t('review.annotate')}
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
        );
      },
    },
  ];

  return (
    <Table<ReviewItem>
      className={`${listStyles.table} ${stacked ? styles.stacked : ''}`}
      rowKey="id"
      columns={columns}
      dataSource={items}
      loading={loading}
      tableLayout="fixed"
      showHeader={!stacked}
      onRow={(item) => {
        const level = riskLevel(item.risk);
        return {
          onClick: (event) => openRow(event, item),
          className: level ? `${styles.row} ${styles[level]}` : styles.row,
        };
      }}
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
            title={t(`review.empty.${state.view}.title`)}
            hint={t(`review.empty.${state.view}.hint`)}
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
