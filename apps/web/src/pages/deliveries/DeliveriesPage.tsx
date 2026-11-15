import { App, Button, DatePicker, Popconfirm, Select, Table, Tooltip } from 'antd';
import type { TableColumnsType } from 'antd';
import dayjs from 'dayjs';
import {
  CalendarDays,
  CalendarRange,
  CloudOff,
  Eye,
  MailX,
  RotateCcw,
  SearchX,
  Send,
} from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import type { DigestIssue, DigestPeriod, DigestStatus } from '@/api/digests';
import { DIGEST_PERIODS, DIGEST_STATUSES, useDigestIssues, useResendDigest } from '@/api/digests';
import { useIsAdmin } from '@/api/session';
import { useRecipientRules } from '@/api/settings';
import { describeError } from '@/app/errorMessage';
import { AdminButton } from '@/components/AdminButton';
import { ListEmpty, ListFilters, ListHead, ListPanel } from '@/components/ListPanel';
import listStyles from '@/components/ListPanel.module.css';
import { PageHeader } from '@/components/PageHeader';
import { paginationOf } from '@/components/pagination';
import { StatusScreen } from '@/components/StatusScreen';
import { useFormat } from '@/i18n/format';

import styles from './DeliveriesPage.module.css';
import type { DeliveryListState } from './deliveriesState';
import {
  activeDeliveryFilters,
  NO_DELIVERY_FILTERS,
  readDeliveryState,
  resendBlock,
  writeDeliveryState,
} from './deliveriesState';
import { DeliveryRows, DigestStatusTag, RecipientSummary } from './DeliveryParts';
import { DigestPreview } from './DigestPreview';

const ALL = 0;
const DAY = 'YYYY-MM-DD';

/** Every issued digest with its recipients; filters and page live in the URL. */
export function DeliveriesPage() {
  const { t } = useTranslation();
  const [search, setSearch] = useSearchParams();
  const state = readDeliveryState(search);
  const issues = useDigestIssues(state);
  const [previewId, setPreviewId] = useState<number>();
  const filtered = activeDeliveryFilters(state) > 0;

  const update = (changes: Partial<DeliveryListState>) => {
    const page = 'page' in changes ? (changes.page ?? 1) : 1;
    setSearch(writeDeliveryState({ ...state, ...changes, page }), { replace: true });
  };
  const clear = () => update(NO_DELIVERY_FILTERS);

  return (
    <>
      <PageHeader
        title={t('pages.deliveries.title')}
        description={t('pages.deliveries.description')}
      />
      <ListPanel id="deliveries-heading">
        <ListHead
          id="deliveries-heading"
          total={issues.data?.total}
          unit={t('deliveries.total', { count: issues.data?.total ?? 0 })}
          title={t('pages.deliveries.title')}
          hint={t('deliveries.hint')}
          fetching={issues.isFetching}
          onRefresh={() => void issues.refetch()}
        />
        <DeliveryFilterBar value={state} onChange={update} onClear={clear} />

        {issues.error && !issues.data ? (
          <StatusScreen
            icon={CloudOff}
            tone="danger"
            title={t('deliveries.error')}
            description={describeError(issues.error, t)}
            actions={
              <Button
                type="primary"
                loading={issues.isFetching}
                onClick={() => void issues.refetch()}
              >
                {t('list.retry')}
              </Button>
            }
          />
        ) : (
          <div
            className={listStyles.tableWrap}
            data-refreshing={issues.isPlaceholderData || undefined}
          >
            <DeliveryTable
              state={state}
              items={issues.data?.items}
              total={issues.data?.total ?? 0}
              loading={issues.isPending}
              filtered={filtered}
              onChange={update}
              onClear={clear}
              onPreview={setPreviewId}
            />
          </div>
        )}
      </ListPanel>
      <DigestPreview id={previewId} onClose={() => setPreviewId(undefined)} />
    </>
  );
}

interface DeliveryFilterBarProps {
  value: DeliveryListState;
  onChange: (changes: Partial<DeliveryListState>) => void;
  onClear: () => void;
}

function DeliveryFilterBar({ value, onChange, onClear }: DeliveryFilterBarProps) {
  const { t } = useTranslation();
  const rules = useRecipientRules();
  return (
    <ListFilters
      label={t('deliveries.filters.label')}
      active={activeDeliveryFilters(value)}
      onClear={onClear}
    >
      <Select<DigestPeriod | ''>
        className={styles.periodSelect}
        value={value.period ?? ''}
        options={[
          { value: '', label: t('deliveries.filters.allPeriods') },
          ...DIGEST_PERIODS.map((p) => ({ value: p, label: t(`digestPeriods.${p}`) })),
        ]}
        onChange={(period) => onChange({ period: period || undefined })}
        aria-label={t('deliveries.filters.period')}
        popupMatchSelectWidth={false}
      />
      <Select<number>
        className={styles.ruleSelect}
        value={value.ruleId ?? ALL}
        options={[
          { value: ALL, label: t('deliveries.filters.allRules') },
          ...(rules.data ?? []).map((rule) => ({
            value: rule.id,
            label: rule.enabled
              ? rule.name
              : t('deliveries.filters.disabledRule', { name: rule.name }),
          })),
        ]}
        onChange={(id) => onChange({ ruleId: id === ALL ? undefined : id })}
        loading={rules.isPending}
        showSearch={{ optionFilterProp: 'label' }}
        aria-label={t('deliveries.filters.rule')}
        popupMatchSelectWidth={false}
      />
      <Select<DigestStatus[]>
        mode="multiple"
        className={styles.statusSelect}
        value={value.statuses}
        options={DIGEST_STATUSES.map((s) => ({ value: s, label: t(`digestStatuses.${s}`) }))}
        optionRender={(option) => <DigestStatusTag status={option.value as DigestStatus} />}
        onChange={(statuses) => onChange({ statuses })}
        placeholder={t('deliveries.filters.status')}
        aria-label={t('deliveries.filters.status')}
        maxTagCount="responsive"
        allowClear
        showSearch={false}
        popupMatchSelectWidth={false}
      />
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
        placeholder={[t('list.from'), t('list.to')]}
        suffix={<CalendarRange size={15} aria-hidden="true" />}
        aria-label={t('deliveries.filters.dates')}
      />
    </ListFilters>
  );
}

interface DeliveryTableProps {
  state: DeliveryListState;
  items: DigestIssue[] | undefined;
  total: number;
  loading: boolean;
  filtered: boolean;
  onChange: (changes: Partial<DeliveryListState>) => void;
  onClear: () => void;
  onPreview: (id: number) => void;
}

function DeliveryTable({
  state,
  items,
  total,
  loading,
  filtered,
  onChange,
  onClear,
  onPreview,
}: DeliveryTableProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const { message } = App.useApp();
  const admin = useIsAdmin();
  const rules = useRecipientRules();
  const resend = useResendDigest();

  const periodLabel = (issue: DigestIssue) => {
    const first = dayjs(issue.business_date);
    if (issue.period === 'daily') return first.format(t('digests.formats.picker'));
    return t('digests.formats.weekRange', {
      start: first.format(t('digests.formats.short')),
      end: first.add(6, 'day').format(t('digests.formats.long')),
    });
  };

  const confirmResend = (issue: DigestIssue) =>
    resend.mutateAsync(issue.id).then(
      (next) => void message.success(t('deliveries.resend.done', { revision: next.revision })),
      // The query client reports the error; the confirmation just closes.
      () => undefined,
    );

  const columns: TableColumnsType<DigestIssue> = [
    {
      key: 'period',
      title: t('deliveries.columns.period'),
      render: (_, issue) => {
        const Icon = issue.period === 'daily' ? CalendarDays : CalendarRange;
        return (
          <div className={styles.periodCell}>
            <span className={styles.periodIcon} data-period={issue.period} aria-hidden="true">
              <Icon size={15} />
            </span>
            <span className={styles.stack}>
              <strong>{periodLabel(issue)}</strong>
              <span className={styles.muted}>{t(`digestPeriods.${issue.period}`)}</span>
            </span>
          </div>
        );
      },
    },
    {
      key: 'rule',
      title: t('deliveries.columns.rule'),
      render: (_, issue) => (
        <span className={styles.stack}>
          <span className={styles.ruleName}>{issue.rule.name}</span>
          <span className={styles.muted}>{t(`digestLanguages.${issue.language}`)}</span>
        </span>
      ),
    },
    {
      key: 'revision',
      title: t('deliveries.columns.revision'),
      width: 96,
      render: (_, issue) => (
        <span className={styles.revision} data-resent={issue.revision > 1 || undefined}>
          {t('deliveries.revision', { revision: issue.revision })}
        </span>
      ),
    },
    {
      key: 'status',
      title: t('deliveries.columns.status'),
      width: 130,
      render: (_, issue) => {
        const tag = <DigestStatusTag status={issue.status} />;
        if (!issue.error_code) return tag;
        return <Tooltip title={issue.error_code}>{tag}</Tooltip>;
      },
    },
    {
      key: 'recipients',
      title: t('deliveries.columns.recipients'),
      width: 170,
      render: (_, issue) => <RecipientSummary deliveries={issue.deliveries} />,
    },
    {
      key: 'sent',
      title: t('deliveries.columns.sent'),
      width: 120,
      render: (_, issue) => {
        if (!issue.sent_at) return <span className={styles.muted}>–</span>;
        const at = dayjs(issue.sent_at);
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
      title: <span className={styles.actionsTitle}>{t('deliveries.columns.actions')}</span>,
      width: 190,
      align: 'end',
      render: (_, issue) => {
        const block = resendBlock(issue, items ?? [], rules.data);
        const button = (
          <AdminButton
            size="small"
            icon={<RotateCcw size={14} />}
            disabled={!!block}
            loading={resend.isPending && resend.variables === issue.id}
          >
            {t('deliveries.resend.action')}
          </AdminButton>
        );
        return (
          <span className={styles.actions}>
            <Button size="small" icon={<Eye size={14} />} onClick={() => onPreview(issue.id)}>
              {t('deliveries.preview.action')}
            </Button>
            {admin && block ? (
              <Tooltip title={t(`errors.details.${block}`)}>
                <span className={styles.disabledWrap}>{button}</span>
              </Tooltip>
            ) : (
              <Popconfirm
                title={t('deliveries.resend.title')}
                description={
                  <span className={styles.confirm}>
                    {t('deliveries.resend.description', { revision: issue.revision + 1 })}
                  </span>
                }
                okText={t('deliveries.resend.confirm')}
                cancelText={t('list.cancel')}
                icon={<Send size={16} className={styles.confirmIcon} />}
                disabled={!admin || !!block}
                onConfirm={() => confirmResend(issue)}
              >
                {button}
              </Popconfirm>
            )}
          </span>
        );
      },
    },
  ];

  return (
    <Table<DigestIssue>
      className={listStyles.table}
      rowKey="id"
      columns={columns}
      dataSource={items}
      loading={loading}
      scroll={{ x: 980 }}
      expandable={{
        expandedRowRender: (issue) => <DeliveryRows deliveries={issue.deliveries} />,
        rowExpandable: (issue) => issue.deliveries.length > 0,
      }}
      onChange={(pagination) => {
        const pageSize = pagination.pageSize ?? state.pageSize;
        onChange({
          pageSize,
          page: pageSize !== state.pageSize ? 1 : (pagination.current ?? 1),
        });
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
            title={t('deliveries.empty.filtered')}
            hint={t('deliveries.empty.filteredHint')}
            action={<Button onClick={onClear}>{t('list.clearFilters')}</Button>}
          />
        ) : (
          <ListEmpty
            icon={MailX}
            title={t('deliveries.empty.title')}
            hint={t('deliveries.empty.hint')}
          />
        ),
      }}
    />
  );
}
