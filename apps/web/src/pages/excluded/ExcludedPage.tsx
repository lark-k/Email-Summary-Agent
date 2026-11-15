import {
  App,
  Button,
  DatePicker,
  Dropdown,
  Popconfirm,
  Segmented,
  Select,
  Table,
  Tooltip,
} from 'antd';
import type { TableColumnsType } from 'antd';
import dayjs from 'dayjs';
import {
  AtSign,
  BellOff,
  CalendarRange,
  ChevronDown,
  CloudOff,
  Globe,
  Megaphone,
  MessagesSquare,
  SearchX,
  ShieldCheck,
  Undo2,
  Users,
} from 'lucide-react';
import type { CSSProperties } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation, useSearchParams } from 'react-router';

import type { AllowTarget, ExclusionItem } from '@/api/exclusions';
import { useAllowSender, useExclusions, useRestoreExclusion } from '@/api/exclusions';
import { useIsAdmin } from '@/api/session';
import { useGroups } from '@/api/settings';
import type { ExclusionKind } from '@/api/threads';
import { describeError } from '@/app/errorMessage';
import { AdminButton } from '@/components/AdminButton';
import { ListEmpty, ListFilters, ListHead, ListPanel } from '@/components/ListPanel';
import listStyles from '@/components/ListPanel.module.css';
import { PageHeader } from '@/components/PageHeader';
import { paginationOf } from '@/components/pagination';
import { StatusScreen } from '@/components/StatusScreen';
import { GroupTags } from '@/components/ThreadBadges';
import { useFormat } from '@/i18n/format';
import { hueOf, initials } from '@/pages/threads/text';

import styles from './ExcludedPage.module.css';
import type { ExcludedListState } from './excludedState';
import {
  activeExcludedFilters,
  domainOf,
  NO_EXCLUDED_FILTERS,
  readExcludedState,
  writeExcludedState,
} from './excludedState';

const ALL_GROUPS = 0;
const DAY = 'YYYY-MM-DD';
const OTHER: Record<ExclusionKind, ExclusionKind> = {
  marketing: 'system_notification',
  system_notification: 'marketing',
};

/** Mail kept out of classification; an admin restores it or allow-lists the sender. */
export function ExcludedPage() {
  const { t } = useTranslation();
  const format = useFormat();
  const [search, setSearch] = useSearchParams();
  const state = readExcludedState(search);
  const list = useExclusions(state);
  const other = useExclusions({
    kind: OTHER[state.kind],
    groupId: state.groupId,
    dateFrom: state.dateFrom,
    dateTo: state.dateTo,
    page: 1,
    pageSize: 1,
  });
  const groups = useGroups();
  const filtered = activeExcludedFilters(state) > 0;

  const update = (changes: Partial<ExcludedListState>) => {
    const page = 'page' in changes ? (changes.page ?? 1) : 1;
    setSearch(writeExcludedState({ ...state, ...changes, page }), { replace: true });
  };
  const clear = () => update(NO_EXCLUDED_FILTERS);
  const countOf = (kind: ExclusionKind) =>
    (kind === state.kind ? list.data?.total : other.data?.total) ?? undefined;
  const kindKey = state.kind === 'marketing' ? 'marketing' : 'system';

  return (
    <>
      <PageHeader title={t('pages.excluded.title')} description={t('pages.excluded.description')} />
      <ListPanel id="excluded-heading">
        <ListHead
          id="excluded-heading"
          total={list.data?.total}
          unit={t(`excluded.total.${kindKey}`, { count: list.data?.total ?? 0 })}
          title={t('pages.excluded.title')}
          hint={t(`excluded.hint.${kindKey}`)}
          fetching={list.isFetching}
          onRefresh={() => {
            void list.refetch();
            void other.refetch();
          }}
        />
        <ListFilters
          label={t('excluded.filters.label')}
          active={activeExcludedFilters(state)}
          onClear={clear}
        >
          <Segmented<ExclusionKind>
            className={styles.kinds}
            value={state.kind}
            onChange={(kind) => update({ kind })}
            aria-label={t('excluded.filters.kind')}
            options={(['marketing', 'system_notification'] as const).map((kind) => {
              const Icon = kind === 'marketing' ? Megaphone : BellOff;
              const count = countOf(kind);
              return {
                value: kind,
                label: (
                  <span className={styles.kind}>
                    <Icon size={14} aria-hidden="true" />
                    {t(`excluded.kinds.${kind}`)}
                    {count !== undefined && (
                      <span className={styles.kindCount}>{format.number(count)}</span>
                    )}
                  </span>
                ),
              };
            })}
          />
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
          <DatePicker.RangePicker
            className={styles.range}
            value={[
              state.dateFrom ? dayjs(state.dateFrom) : null,
              state.dateTo ? dayjs(state.dateTo) : null,
            ]}
            onChange={(range) =>
              update({
                dateFrom: range?.[0]?.format(DAY) ?? undefined,
                dateTo: range?.[1]?.format(DAY) ?? undefined,
              })
            }
            allowEmpty={[true, true]}
            placeholder={[t('list.from'), t('list.to')]}
            suffix={<CalendarRange size={15} aria-hidden="true" />}
            aria-label={t('excluded.filters.dates')}
          />
        </ListFilters>

        {list.error && !list.data ? (
          <StatusScreen
            icon={CloudOff}
            tone="danger"
            title={t('excluded.error')}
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
            <ExcludedTable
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

interface ExcludedTableProps {
  state: ExcludedListState;
  items: ExclusionItem[] | undefined;
  total: number;
  loading: boolean;
  filtered: boolean;
  onChange: (changes: Partial<ExcludedListState>) => void;
  onClear: () => void;
}

function ExcludedTable({
  state,
  items,
  total,
  loading,
  filtered,
  onChange,
  onClear,
}: ExcludedTableProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const location = useLocation();
  const from = { from: `${location.pathname}${location.search}` };
  const { message, modal } = App.useApp();
  const admin = useIsAdmin();
  const restore = useRestoreExclusion();
  const allow = useAllowSender();
  const marketing = state.kind === 'marketing';

  const confirmRestore = (item: ExclusionItem) =>
    restore.mutateAsync(item.id).then(
      () => void message.success(t('excluded.restore.done')),
      () => undefined,
    );

  const confirmAllow = (item: ExclusionItem, target: AllowTarget) => {
    const value =
      target === 'sender' ? item.message.from_address! : domainOf(item.message.from_address)!;
    modal.confirm({
      title: t(`excluded.allow.confirm.${target}`, { value }),
      content: t('excluded.allow.confirm.content'),
      icon: <ShieldCheck size={20} className={styles.confirmIcon} />,
      okText: t('excluded.allow.confirm.ok'),
      cancelText: t('list.cancel'),
      onOk: () =>
        allow.mutateAsync({ id: item.id, target }).then(
          (result) =>
            void message.success(
              t(result.created ? 'excluded.allow.done' : 'excluded.allow.exists', {
                value: result.entry.value,
              }),
            ),
          () => undefined,
        ),
    });
  };

  const columns: TableColumnsType<ExclusionItem> = [
    {
      key: 'sender',
      title: t('excluded.columns.sender'),
      width: 230,
      render: (_, item) => {
        const { from_name: name, from_address: address } = item.message;
        return (
          <div className={styles.sender}>
            <span
              className={styles.avatar}
              style={{ '--hue': hueOf(address ?? name) } as CSSProperties}
              aria-hidden="true"
            >
              {initials(name || address)}
            </span>
            <span className={styles.stack}>
              <strong>{name || address || t('excluded.unknownSender')}</strong>
              {name && address && <span className={styles.muted}>{address}</span>}
            </span>
          </div>
        );
      },
    },
    {
      key: 'subject',
      title: t('excluded.columns.subject'),
      render: (_, item) => (
        <span className={styles.subjectCell}>
          <span className={styles.subject}>{item.message.subject || t('threads.noSubject')}</span>
          {item.message.thread_id && (
            <Tooltip title={t('excluded.openThread')}>
              <Link
                to={`/threads/${item.message.thread_id}`}
                state={from}
                className={styles.threadLink}
                aria-label={t('excluded.openThread')}
              >
                <MessagesSquare size={14} />
              </Link>
            </Tooltip>
          )}
        </span>
      ),
    },
    {
      key: 'rule',
      title: t('excluded.columns.rule'),
      width: 210,
      render: (_, item) => (
        <span className={styles.stack}>
          <span className={styles.rule}>
            {t(`filterRules.${item.rule}`, { defaultValue: item.rule })}
          </span>
          {item.detail && <code className={styles.detail}>{item.detail}</code>}
        </span>
      ),
    },
    {
      key: 'groups',
      title: t('excluded.columns.groups'),
      width: 140,
      render: (_, item) => <GroupTags groups={item.message.groups} />,
    },
    {
      key: 'received',
      title: t('excluded.columns.received'),
      width: 112,
      render: (_, item) => {
        const at = dayjs(item.message.internal_date);
        return (
          <Tooltip title={at.format(t('threads.formats.full'))}>
            <span className={styles.stack}>
              <span className={styles.when}>{at.format(t('threads.formats.day'))}</span>
              <span className={styles.muted}>{at.format('HH:mm')}</span>
            </span>
          </Tooltip>
        );
      },
    },
    {
      key: 'actions',
      title: t('excluded.columns.actions'),
      width: marketing ? 210 : 110,
      align: 'end',
      render: (_, item) => {
        const address = item.message.from_address;
        const domain = domainOf(address);
        return (
          <span className={styles.actions}>
            <Popconfirm
              title={t('excluded.restore.title')}
              description={
                <span className={styles.confirm}>{t('excluded.restore.description')}</span>
              }
              okText={t('excluded.restore.confirm')}
              cancelText={t('list.cancel')}
              icon={<Undo2 size={16} className={styles.confirmIcon} />}
              disabled={!admin}
              onConfirm={() => confirmRestore(item)}
            >
              <AdminButton
                size="small"
                icon={<Undo2 size={14} />}
                loading={restore.isPending && restore.variables === item.id}
              >
                {t('excluded.restore.action')}
              </AdminButton>
            </Popconfirm>
            {marketing && (
              <Dropdown
                disabled={!admin || !address}
                trigger={['click']}
                menu={{
                  items: [
                    {
                      key: 'sender',
                      icon: <AtSign size={14} />,
                      label: t('excluded.allow.sender', { value: address }),
                    },
                    {
                      key: 'domain',
                      icon: <Globe size={14} />,
                      label: t('excluded.allow.domain', { value: domain }),
                      disabled: !domain,
                    },
                  ],
                  onClick: ({ key }) => confirmAllow(item, key as AllowTarget),
                }}
              >
                <AdminButton
                  size="small"
                  icon={<ShieldCheck size={14} />}
                  disabled={!address}
                  loading={allow.isPending && allow.variables?.id === item.id}
                >
                  {t('excluded.allow.action')}
                  <ChevronDown size={13} aria-hidden="true" />
                </AdminButton>
              </Dropdown>
            )}
          </span>
        );
      },
    },
  ];

  return (
    <Table<ExclusionItem>
      className={listStyles.table}
      rowKey="id"
      columns={columns}
      dataSource={items}
      loading={loading}
      scroll={{ x: 1040 }}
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
            title={t('excluded.empty.filtered')}
            hint={t('excluded.empty.filteredHint')}
            action={<Button onClick={onClear}>{t('list.clearFilters')}</Button>}
          />
        ) : (
          <ListEmpty
            icon={marketing ? Megaphone : BellOff}
            title={t(`excluded.empty.${marketing ? 'marketing' : 'system'}`)}
            hint={t('excluded.empty.hint')}
          />
        ),
      }}
    />
  );
}
