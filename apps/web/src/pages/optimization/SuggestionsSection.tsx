import { App, Button, Input, Modal, Segmented, Table, Tooltip } from 'antd';
import type { TableColumnsType } from 'antd';
import dayjs from 'dayjs';
import type { LucideIcon } from 'lucide-react';
import { Eraser, Eye, Lightbulb, Pickaxe, Scale, SearchX, ShieldBan, Tags } from 'lucide-react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { useIsAdmin, useMe } from '@/api/session';
import type {
  SuggestionDetail,
  SuggestionItem,
  SuggestionKind,
  SuggestionPayload,
  SuggestionStatus,
} from '@/api/suggestions';
import {
  MAX_NOTE,
  SUGGESTION_STATUSES,
  useAcceptSuggestion,
  useMineSuggestions,
  useRejectSuggestion,
  useRevokeSuggestion,
  useSuggestion,
  useSuggestions,
} from '@/api/suggestions';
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

const ALL = 'all';
const KIND_ICONS: Record<SuggestionKind, LucideIcon> = {
  domain_filter: ShieldBan,
  category_hint: Tags,
  cleaning_rule: Eraser,
  distinction: Scale,
};

function KindIcon({ kind }: { kind: SuggestionKind }) {
  const Icon = KIND_ICONS[kind];
  return (
    <span className={styles.kindIcon} data-kind={kind} aria-hidden="true">
      <Icon size={15} />
    </span>
  );
}

/** A proposal in words, with category names as the console shows them. */
function useProposalText() {
  const { t } = useTranslation();
  const label = useValueLabel();
  const category = (code: string) => label('category', code);
  return (kind: SuggestionKind, payload: SuggestionPayload): string => {
    if (kind === 'domain_filter' && 'action' in payload) {
      return t(`optimization.suggestions.proposals.${payload.action}`, { value: payload.value });
    }
    if (kind === 'category_hint' && 'category' in payload) {
      return t('optimization.suggestions.proposals.category_hint', {
        category: category(payload.category),
        target: t(`optimization.suggestions.targets.${payload.target}`),
        value: payload.value,
      });
    }
    if (kind === 'cleaning_rule' && 'literal' in payload) {
      return t('optimization.suggestions.proposals.cleaning_rule', { literal: payload.literal });
    }
    if (kind === 'distinction' && 'categories' in payload) {
      const [first = '', second = ''] = payload.categories;
      return t('optimization.suggestions.proposals.distinction', {
        first: category(first),
        second: category(second),
      });
    }
    return JSON.stringify(payload);
  };
}

/** Rules mined from confirmed corrections; accepting one changes only the candidate. */
export function SuggestionsSection() {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [status, setStatus] = useState<SuggestionStatus | undefined>('pending');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const [open, setOpen] = useState<number | null>(null);
  const list = useSuggestions({ status, page, pageSize });
  const mine = useMineSuggestions();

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

  const mineNow = (
    <AdminButton
      icon={<Pickaxe size={15} />}
      loading={mine.isPending}
      onClick={() =>
        mine.mutateAsync().then(
          (counts) => void message.success(t('optimization.suggestions.mined', counts)),
          () => undefined,
        )
      }
    >
      {t('optimization.suggestions.mine')}
    </AdminButton>
  );

  return (
    <Panel
      index={0}
      className={settingsStyles.tableCard}
      aria-labelledby="optimization-suggestions"
    >
      <SectionHead
        id="optimization-suggestions"
        title={t('optimization.suggestions.title', { count: list.data.total })}
        hint={t('optimization.suggestions.hint')}
        mode="candidate"
        extra={mineNow}
      />
      <div className={styles.toolbar}>
        <Segmented<SuggestionStatus | typeof ALL>
          size="small"
          value={status ?? ALL}
          onChange={(value) => {
            setStatus(value === ALL ? undefined : value);
            setPage(1);
          }}
          aria-label={t('optimization.suggestions.status')}
          options={[
            ...SUGGESTION_STATUSES.map((value) => ({
              value,
              label: t(`optimization.suggestions.statuses.${value}`),
            })),
            { value: ALL, label: t('optimization.suggestions.allStatuses') },
          ]}
        />
      </div>
      {list.data.total === 0 ? (
        status === 'pending' ? (
          <ListEmpty
            icon={Lightbulb}
            title={t('optimization.suggestions.empty.pending')}
            hint={t('optimization.suggestions.empty.hint')}
            action={mineNow}
          />
        ) : (
          <ListEmpty
            icon={SearchX}
            title={t('optimization.suggestions.empty.filtered')}
            hint={t('optimization.suggestions.empty.hint')}
          />
        )
      ) : (
        <SuggestionTable
          items={list.data.items}
          total={list.data.total}
          page={page}
          pageSize={pageSize}
          refreshing={list.isPlaceholderData}
          onOpen={setOpen}
          onPage={(next, size) => {
            setPage(size !== pageSize ? 1 : next);
            setPageSize(size);
          }}
        />
      )}
      <SuggestionDialog id={open} onClose={() => setOpen(null)} />
    </Panel>
  );
}

interface SuggestionTableProps {
  items: SuggestionItem[];
  total: number;
  page: number;
  pageSize: number;
  refreshing: boolean;
  onOpen: (id: number) => void;
  onPage: (page: number, pageSize: number) => void;
}

function SuggestionTable({
  items,
  total,
  page,
  pageSize,
  refreshing,
  onOpen,
  onPage,
}: SuggestionTableProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const admin = useIsAdmin();
  const proposal = useProposalText();

  const columns: TableColumnsType<SuggestionItem> = [
    {
      key: 'proposal',
      title: t('optimization.suggestions.columns.proposal'),
      render: (_, item) => (
        <span className={styles.proposal}>
          <KindIcon kind={item.kind} />
          <span className={settingsStyles.stack}>
            <strong>{proposal(item.kind, item.accepted_payload ?? item.payload)}</strong>
            <span className={settingsStyles.muted}>
              {t(`optimization.suggestions.kinds.${item.kind}`)}
            </span>
          </span>
        </span>
      ),
    },
    {
      key: 'support',
      title: t('optimization.suggestions.columns.support'),
      width: 120,
      render: (_, item) => (
        <span className={styles.support}>
          {t('optimization.suggestions.support', { count: item.support_count })}
        </span>
      ),
    },
    {
      key: 'refreshed',
      title: t('optimization.suggestions.columns.refreshed'),
      width: 130,
      render: (_, item) => {
        const at = dayjs(item.refreshed_at);
        return (
          <Tooltip title={at.format(t('threads.formats.full'))}>
            <span className={settingsStyles.muted}>{at.format(t('threads.formats.day'))}</span>
          </Tooltip>
        );
      },
    },
    {
      key: 'status',
      title: t('optimization.suggestions.columns.status'),
      width: 110,
      render: (_, item) => (
        <span className={styles.status} data-status={item.status}>
          {t(`optimization.suggestions.statuses.${item.status}`)}
        </span>
      ),
    },
    {
      key: 'actions',
      title: t('settings.columns.actions'),
      width: 110,
      align: 'end',
      render: (_, item) =>
        admin && (item.status === 'pending' || item.status === 'accepted') ? (
          <Button size="small" type="primary" ghost onClick={() => onOpen(item.id)}>
            {t('optimization.suggestions.review')}
          </Button>
        ) : (
          <Button size="small" icon={<Eye size={13} />} onClick={() => onOpen(item.id)}>
            {t('optimization.suggestions.view')}
          </Button>
        ),
    },
  ];

  return (
    <div className={listStyles.tableWrap} data-refreshing={refreshing || undefined}>
      <Table<SuggestionItem>
        className={listStyles.table}
        rowKey="id"
        columns={columns}
        dataSource={items}
        scroll={{ x: 860 }}
        onChange={(pagination) => onPage(pagination.current ?? 1, pagination.pageSize ?? pageSize)}
        pagination={paginationOf({ page, pageSize, total, t, number: format.number })}
      />
    </div>
  );
}

function SuggestionDialog({ id, onClose }: { id: number | null; onClose: () => void }) {
  const { t } = useTranslation();
  const detail = useSuggestion(id);
  return (
    <Modal
      open={id !== null}
      title={t('optimization.suggestions.dialog.title', { id })}
      onCancel={onClose}
      footer={null}
      width={620}
      centered
      classNames={{ body: styles.reviewBody }}
      destroyOnHidden
    >
      {detail.data ? (
        <SuggestionReview item={detail.data} onClose={onClose} />
      ) : (
        <div
          className={styles.dialogLoading}
          role="status"
          aria-label={t('optimization.loading')}
        />
      )}
    </Modal>
  );
}

function SuggestionReview({ item, onClose }: { item: SuggestionDetail; onClose: () => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const admin = useIsAdmin();
  const me = useMe().data;
  const proposal = useProposalText();
  const label = useValueLabel();
  const accept = useAcceptSuggestion();
  const reject = useRejectSuggestion();
  const formId = useId();
  const payload = item.accepted_payload ?? item.payload;
  const generated = 'rule' in payload ? payload.rule : '';
  const [rule, setRule] = useState(generated);
  const [note, setNote] = useState('');
  const revoke = useRevokeSuggestion();
  const deciding = admin && item.status === 'pending';
  const revoking = admin && item.status === 'accepted';
  const date = (value: string) => dayjs(value).format(t('threads.formats.dateTime'));
  const who = (id: number | null) =>
    id === me?.id ? t('annotations.by.you') : t('annotations.by.admin', { id });
  const ruleMissing = item.kind === 'distinction' && !rule.trim();
  const revokeEffect = t(
    item.kind !== 'domain_filter'
      ? 'optimization.suggestions.dialog.revokeEffect'
      : item.filter_entry_id === null
        ? 'optimization.suggestions.dialog.revokeKeepsEntry'
        : 'optimization.suggestions.dialog.revokeRemovesEntry',
    { value: 'value' in payload ? payload.value : '' },
  );

  const revokeNow = () =>
    revoke.mutateAsync({ id: item.id, note: note.trim() || undefined }).then(
      () => {
        void message.success(t('optimization.suggestions.dialog.revoked'));
        onClose();
      },
      () => undefined,
    );

  const decide = (action: 'accept' | 'reject') => {
    const input = { id: item.id, note: note.trim() || undefined };
    const saving =
      action === 'accept'
        ? accept.mutateAsync({
            ...input,
            rule:
              item.kind === 'distinction' && rule.trim() !== generated ? rule.trim() : undefined,
          })
        : reject.mutateAsync(input);
    return saving.then(
      () => {
        void message.success(
          t(
            action === 'accept'
              ? 'optimization.suggestions.dialog.accepted'
              : 'optimization.suggestions.dialog.rejected',
          ),
        );
        onClose();
      },
      () => undefined,
    );
  };

  return (
    <div className={styles.review}>
      <p className={styles.reviewProposal}>
        <KindIcon kind={item.kind} />
        <span className={settingsStyles.stack}>
          <strong>{proposal(item.kind, payload)}</strong>
          <span className={settingsStyles.muted}>
            {t(`optimization.suggestions.kinds.${item.kind}`)}
          </span>
        </span>
      </p>
      <p className={styles.reviewMeta}>
        {t('optimization.suggestions.dialog.evidence', {
          count: item.support_count,
          from: dayjs(item.window_start).format(t('threads.formats.day')),
          to: dayjs(item.window_end).format(t('threads.formats.day')),
        })}
      </p>

      {item.kind === 'distinction' && (
        <div className={styles.field}>
          <label htmlFor={`${formId}-rule`} className={styles.fieldLabel}>
            {t('optimization.suggestions.dialog.rule')}
          </label>
          <Input.TextArea
            id={`${formId}-rule`}
            value={rule}
            onChange={(event) => setRule(event.target.value)}
            readOnly={!deciding}
            maxLength={MAX_NOTE}
            autoSize={{ minRows: 3, maxRows: 8 }}
            status={deciding && ruleMissing ? 'error' : undefined}
          />
          <span className={settingsStyles.muted}>
            {deciding && ruleMissing
              ? t('optimization.suggestions.dialog.ruleRequired')
              : t('optimization.suggestions.dialog.ruleHint')}
          </span>
        </div>
      )}

      <div className={styles.field}>
        <span className={styles.fieldLabel}>{t('optimization.suggestions.dialog.examples')}</span>
        {item.examples.length === 0 ? (
          <span className={settingsStyles.muted}>
            {t('optimization.suggestions.dialog.noExamples')}
          </span>
        ) : (
          <ul className={styles.examples}>
            {item.examples.map((example) => (
              <li key={example.id} className={styles.example}>
                <span className={styles.exampleHead}>
                  <span className={styles.categoryTag}>{label('category', example.category)}</span>
                  <Link to={`/threads/${example.thread_id}`} className={styles.exampleSubject}>
                    {example.subject || t('threads.noSubject')}
                  </Link>
                </span>
                <span className={styles.exampleText}>{example.text}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      {deciding ? (
        <>
          <div className={styles.field}>
            <label htmlFor={`${formId}-note`} className={styles.fieldLabel}>
              {t('optimization.suggestions.dialog.note')}
            </label>
            <Input.TextArea
              id={`${formId}-note`}
              value={note}
              onChange={(event) => setNote(event.target.value)}
              placeholder={t('optimization.suggestions.dialog.notePlaceholder')}
              maxLength={MAX_NOTE}
              autoSize={{ minRows: 2, maxRows: 4 }}
            />
          </div>
          <p className={settingsStyles.modalNote}>{t('optimization.suggestions.dialog.effect')}</p>
          <div className={styles.dialogFooter}>
            <Button onClick={onClose}>{t('list.cancel')}</Button>
            <Button
              danger
              loading={reject.isPending}
              disabled={accept.isPending}
              onClick={() => void decide('reject')}
            >
              {t('optimization.suggestions.dialog.reject')}
            </Button>
            <Button
              type="primary"
              loading={accept.isPending}
              disabled={reject.isPending || ruleMissing}
              onClick={() => void decide('accept')}
            >
              {t('optimization.suggestions.dialog.accept')}
            </Button>
          </div>
        </>
      ) : (
        <>
          {item.decided_at && (
            <p className={styles.reviewMeta}>
              {t('optimization.suggestions.dialog.decided', {
                status: t(
                  `optimization.suggestions.statuses.${item.status === 'revoked' ? 'accepted' : item.status}`,
                ),
                who: who(item.decided_by_id),
                date: date(item.decided_at),
              })}
              {item.decision_note && ` · ${item.decision_note}`}
            </p>
          )}
          {item.revoked_at && (
            <p className={styles.reviewMeta}>
              {t('optimization.suggestions.dialog.decided', {
                status: t('optimization.suggestions.statuses.revoked'),
                who: who(item.revoked_by_id),
                date: date(item.revoked_at),
              })}
              {item.revocation_note && ` · ${item.revocation_note}`}
            </p>
          )}
          {revoking && (
            <div className={styles.field}>
              <label htmlFor={`${formId}-revoke`} className={styles.fieldLabel}>
                {t('optimization.suggestions.dialog.note')}
              </label>
              <Input.TextArea
                id={`${formId}-revoke`}
                value={note}
                onChange={(event) => setNote(event.target.value)}
                placeholder={t('optimization.suggestions.dialog.revokePlaceholder')}
                maxLength={MAX_NOTE}
                autoSize={{ minRows: 2, maxRows: 4 }}
              />
              <p className={settingsStyles.modalNote}>{revokeEffect}</p>
            </div>
          )}
          <div className={styles.dialogFooter}>
            <Button onClick={onClose}>{t('optimization.suggestions.dialog.close')}</Button>
            {revoking && (
              <Button danger loading={revoke.isPending} onClick={() => void revokeNow()}>
                {t('optimization.suggestions.dialog.revoke')}
              </Button>
            )}
          </div>
        </>
      )}
    </div>
  );
}
