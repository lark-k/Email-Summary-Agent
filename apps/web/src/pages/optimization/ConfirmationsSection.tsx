import { App, Button, Segmented, Table, Tooltip } from 'antd';
import type { TableColumnsType } from 'antd';
import dayjs from 'dayjs';
import { ArrowRight, BadgeCheck, FlaskConical, Library, PartyPopper, SearchX } from 'lucide-react';
import type { Key, ReactNode } from 'react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation } from 'react-router';

import type { AnnotationStage, PendingAnnotation, Purpose } from '@/api/annotations';
import {
  ANNOTATION_STAGES,
  PURPOSES,
  usePendingAnnotations,
  useConfirmAnnotations,
} from '@/api/annotations';
import type { LicenseIntent } from '@/api/threads';
import { useIsAdmin } from '@/api/session';
import { describeError } from '@/app/errorMessage';
import { DEFAULT_PAGE_SIZE } from '@/app/urlParams';
import { ListEmpty } from '@/components/ListPanel';
import listStyles from '@/components/ListPanel.module.css';
import { paginationOf } from '@/components/pagination';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';
import type { DetailState } from '@/pages/threads/ThreadDetailPage';
import { useValueLabel } from '@/pages/threads/useValueLabel';
import settingsStyles from '@/pages/settings/SettingsPage.module.css';
import { SectionError, SectionHead, SectionLoading } from '@/pages/settings/SettingsParts';

import styles from './OptimizationPage.module.css';

const STAGES = [...new Set(Object.values(ANNOTATION_STAGES))];
const ALL = 'all';
const PURPOSE_ICONS = { train: Library, eval: FlaskConical } as const;

type Choice = 'auto' | Purpose;

/** Corrections waiting for an admin to decide whether they teach or measure the model. */
export function ConfirmationsSection() {
  const { t } = useTranslation();
  const { message, notification } = App.useApp();
  const admin = useIsAdmin();
  const [stage, setStage] = useState<AnnotationStage>();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const [selected, setSelected] = useState<number[]>([]);
  const [choice, setChoice] = useState<Choice>('auto');
  const [running, setRunning] = useState(false);
  const list = usePendingAnnotations({ stage, page, pageSize });
  const confirm = useConfirmAnnotations();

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

  const shown = selected.filter((id) => list.data.items.some((item) => item.id === id));
  const submit = async () => {
    setRunning(true);
    try {
      const rows = await confirm.mutateAsync({
        ids: shown,
        purpose: choice === 'auto' ? undefined : choice,
      });
      setSelected([]);
      void message.success(t('optimization.confirmations.done', { count: rows.length }));
    } catch (error) {
      notification.warning({
        key: 'confirm-many',
        title: t('optimization.confirmations.failed', { count: shown.length }),
        description: describeError(error, t),
        placement: 'bottomRight',
      });
    } finally {
      setRunning(false);
    }
  };

  return (
    <Panel index={0} className={settingsStyles.tableCard} aria-labelledby="optimization-pending">
      <SectionHead
        id="optimization-pending"
        title={t('optimization.confirmations.title', { count: list.data.total })}
        hint={t('optimization.confirmations.hint')}
      />
      <div className={styles.toolbar}>
        <Segmented<AnnotationStage | typeof ALL>
          size="small"
          value={stage ?? ALL}
          onChange={(value) => {
            setStage(value === ALL ? undefined : value);
            setPage(1);
          }}
          aria-label={t('optimization.confirmations.stage')}
          options={[
            { value: ALL, label: t('optimization.confirmations.allStages') },
            ...STAGES.map((value) => ({
              value,
              label: t(`optimization.confirmations.stages.${value}`),
            })),
          ]}
        />
        {admin ? (
          <div className={styles.batch}>
            <Segmented<Choice>
              size="small"
              value={choice}
              onChange={setChoice}
              disabled={running}
              aria-label={t('optimization.confirmations.purpose')}
              options={(['auto', ...PURPOSES] as const).map((value) => ({
                value,
                label: (
                  <Tooltip title={t(`annotations.confirm.choices.${value}.hint`)}>
                    <span>{t(`optimization.confirmations.choices.${value}`)}</span>
                  </Tooltip>
                ),
              }))}
            />
            <Button
              type="primary"
              size="small"
              icon={<BadgeCheck size={14} />}
              loading={running}
              disabled={shown.length === 0}
              onClick={() => void submit()}
            >
              {t('optimization.confirmations.submit', { count: shown.length })}
            </Button>
          </div>
        ) : (
          <span className={settingsStyles.muted}>{t('optimization.confirmations.viewerHint')}</span>
        )}
      </div>
      <PendingTable
        items={list.data.items}
        total={list.data.total}
        page={page}
        pageSize={pageSize}
        refreshing={list.isPlaceholderData}
        selectable={admin}
        selected={shown}
        onSelect={setSelected}
        onPage={(next, size) => {
          setPage(size !== pageSize ? 1 : next);
          setPageSize(size);
        }}
        empty={
          stage ? (
            <ListEmpty
              icon={SearchX}
              title={t('optimization.confirmations.emptyStage')}
              hint={t('optimization.confirmations.emptyHint')}
              action={<Button onClick={() => setStage(undefined)}>{t('list.clearFilters')}</Button>}
            />
          ) : (
            <ListEmpty
              icon={PartyPopper}
              title={t('optimization.confirmations.empty')}
              hint={t('optimization.confirmations.emptyHint')}
            />
          )
        }
      />
    </Panel>
  );
}

interface PendingTableProps {
  items: PendingAnnotation[];
  total: number;
  page: number;
  pageSize: number;
  refreshing: boolean;
  selectable: boolean;
  selected: number[];
  onSelect: (ids: number[]) => void;
  onPage: (page: number, pageSize: number) => void;
  empty: ReactNode;
}

function PendingTable({
  items,
  total,
  page,
  pageSize,
  refreshing,
  selectable,
  selected,
  onSelect,
  onPage,
  empty,
}: PendingTableProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const label = useValueLabel();
  const location = useLocation();
  const from = `${location.pathname}${location.search}`;

  const columns: TableColumnsType<PendingAnnotation> = [
    {
      key: 'thread',
      title: t('optimization.confirmations.columns.thread'),
      render: (_, item) => (
        <span className={settingsStyles.stack}>
          <Link to={`/threads/${item.thread_id}`} state={{ from } satisfies DetailState}>
            {item.thread_subject || t('threads.noSubject')}
          </Link>
          {item.thread_purpose && <ThreadPurpose purpose={item.thread_purpose} />}
        </span>
      ),
    },
    {
      key: 'correction',
      title: t('optimization.confirmations.columns.correction'),
      width: 320,
      render: (_, item) => (
        <span className={styles.correction}>
          <strong>{t(`fields.${item.field}`)}</strong>
          <span className={styles.change}>
            {item.field === 'business_label' ? (
              <span className={styles.after}>
                {item.is_license ? t('labeling.license') : t('labeling.platform')} ·{' '}
                {item.is_license
                  ? t(`routing.intent.${item.license_label as LicenseIntent}`)
                  : label('category', item.platform_label)}
              </span>
            ) : item.action === 'accept' ? (
              <span className={styles.after}>
                {t('annotations.categoryAccepted', { category: label(item.field, item.new_value) })}
              </span>
            ) : (
              <>
                <span className={styles.before}>{label(item.field, item.old_value)}</span>
                <ArrowRight size={13} aria-hidden="true" className={styles.arrow} />
                <span className={styles.after}>{label(item.field, item.new_value)}</span>
              </>
            )}
          </span>
        </span>
      ),
    },
    {
      key: 'reason',
      title: t('optimization.confirmations.columns.reason'),
      width: 240,
      render: (_, item) =>
        item.reason ? (
          <span className={styles.reason}>{item.reason}</span>
        ) : (
          <span className={settingsStyles.muted}>{t('optimization.confirmations.noReason')}</span>
        ),
    },
    {
      key: 'created',
      title: t('optimization.confirmations.columns.created'),
      width: 130,
      render: (_, item) => {
        const at = dayjs(item.created_at);
        return (
          <Tooltip title={at.format(t('threads.formats.full'))}>
            <span className={settingsStyles.muted}>{at.format(t('threads.formats.day'))}</span>
          </Tooltip>
        );
      },
    },
  ];

  if (total === 0) return empty;
  return (
    <div className={listStyles.tableWrap} data-refreshing={refreshing || undefined}>
      <Table<PendingAnnotation>
        className={listStyles.table}
        rowKey="id"
        columns={columns}
        dataSource={items}
        scroll={{ x: 900 }}
        rowSelection={
          selectable
            ? {
                selectedRowKeys: selected,
                onChange: (keys: Key[]) => onSelect(keys.map(Number)),
              }
            : undefined
        }
        onChange={(pagination) => onPage(pagination.current ?? 1, pagination.pageSize ?? pageSize)}
        pagination={paginationOf({ page, pageSize, total, t, number: format.number })}
      />
    </div>
  );
}

function ThreadPurpose({ purpose }: { purpose: Purpose }) {
  const { t } = useTranslation();
  const Icon = PURPOSE_ICONS[purpose];
  return (
    <Tooltip title={t('annotations.confirm.inherited')}>
      <span className={styles.purpose} data-purpose={purpose}>
        <Icon size={12} aria-hidden="true" />
        {t('annotations.usedAs', { purpose: t(`annotations.purposes.${purpose}`) })}
      </span>
    </Tooltip>
  );
}
