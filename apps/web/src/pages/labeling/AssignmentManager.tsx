import { Alert, App, Button, Empty, Input, Modal, Radio, Select, Spin, Table } from 'antd';
import dayjs from 'dayjs';
import { Pencil, Plus, UserRoundCheck } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { LABEL_PAGE_SIZE, type LabelThread, useLabelThreads } from '@/api/annotations';
import {
  type Assignment,
  type AnnotationBatch,
  type Filters,
  useAllocate,
  useAssignments,
  useRenameBatch,
} from '@/api/assignments';
import { useUsers } from '@/api/users';
import listStyles from '@/components/ListPanel.module.css';
import { Panel, PanelHeader } from '@/components/Panel';

import {
  AssignmentFilters,
  AssignmentProgress,
  ConversationFilters,
  ResultSummary,
  type ThreadFilters,
} from './AssignmentFilters';
import { Retry, Status } from './LabelForm';
import styles from './LabelingPage.module.css';

type Person = { value: number; label: string };
const LIMIT = 100;

export default function AssignmentManager() {
  const { t } = useTranslation();
  const users = useUsers();
  const [page, setPage] = useState(1);
  const [filters, setFilters] = useState<Filters>({});
  const [selected, setSelected] = useState<Assignment[]>([]);
  const [dialog, setDialog] = useState<'assign' | 'transfer' | 'rename'>();
  const tasks = useAssignments(filters, page);
  const data = tasks.data;
  const currentBatch = data?.batches.find((item) => item.id === filters.batch_id);
  const filtered =
    filters.assignee_id || filters.batch_id || filters.business_line || filters.status;
  if (users.error) return <Retry error={users.error} retry={() => void users.refetch()} />;
  if (!users.data) return <Spin />;
  const names = new Map(users.data.map((u) => [u.id, u.name || u.email]));
  const people = users.data
    .filter((u) => u.role === 'annotator')
    .map((u) => ({
      value: u.id,
      enabled: u.enabled,
      label: u.name ? `${u.name} · ${u.email}` : u.email,
    }));
  const active = people.filter((person) => person.enabled);
  const replacements = active.filter(
    (person) => !selected.some((row) => row.assignee_id === person.value),
  );
  const changeFilters = (next: Filters) => {
    setFilters(next);
    setSelected([]);
    setPage(1);
  };
  return (
    <Panel index={0} className={styles.manager} aria-labelledby="assignments-title">
      <PanelHeader
        id="assignments-title"
        title={t('assignments.manage')}
        extra={
          <Button
            type="primary"
            icon={<Plus size={16} />}
            disabled={!active.length || !data}
            onClick={() => setDialog('assign')}
          >
            {t('assignments.new')}
          </Button>
        }
      />
      {!active.length && (
        <Alert
          type="info"
          showIcon
          title={t('assignments.needPeople')}
          action={<Link to="/settings?section=users">{t('assignments.manageUsers')}</Link>}
        />
      )}
      <div className={styles.controls}>
        <AssignmentFilters
          filters={filters}
          batches={data?.batches ?? []}
          onChange={changeFilters}
        />
        <Select
          className={styles.people}
          allowClear
          showSearch={{ optionFilterProp: 'label' }}
          aria-label={t('assignments.owner')}
          placeholder={t('assignments.allPeople')}
          options={people}
          value={filters.assignee_id}
          onChange={(assignee_id?: number) => changeFilters({ ...filters, assignee_id })}
        />
        {data && <AssignmentProgress data={data} />}
      </div>
      {data && (currentBatch || data.total > 0) && (
        <div className={styles.summaryRow}>
          <ResultSummary counts={data.result_counts} />
          {currentBatch && (
            <Button
              type="text"
              size="small"
              icon={<Pencil size={14} />}
              onClick={() => setDialog('rename')}
            >
              {t('assignments.rename')}
            </Button>
          )}
        </div>
      )}
      {selected.length > 0 && (
        <div className={styles.controls}>
          <span>{t('assignments.selected', { size: selected.length, limit: LIMIT })}</span>
          <Button type="text" onClick={() => setSelected([])}>
            {t('assignments.clear')}
          </Button>
          <Button
            disabled={selected.length > LIMIT || !replacements.length}
            icon={<UserRoundCheck size={15} />}
            onClick={() => setDialog('transfer')}
          >
            {t('assignments.transfer')}
          </Button>
          {!replacements.length && (
            <Link to="/settings?section=users">{t('assignments.needReplacement')}</Link>
          )}
        </div>
      )}
      {tasks.error ? (
        <Retry error={tasks.error} retry={() => void tasks.refetch()} />
      ) : (
        <Table<Assignment>
          rowKey="id"
          size="middle"
          className={listStyles.table}
          loading={tasks.isPending}
          rowSelection={{
            preserveSelectedRowKeys: true,
            selectedRowKeys: selected.map((row) => row.id),
            onChange: (_, rows) => setSelected(rows),
          }}
          scroll={{ x: 870 }}
          dataSource={data?.items ?? []}
          locale={{
            emptyText: (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={t(filtered ? 'assignments.noMatches' : 'assignments.notStarted')}
              />
            ),
          }}
          pagination={{
            current: page,
            pageSize: LABEL_PAGE_SIZE,
            total: data?.total,
            showSizeChanger: false,
            onChange: setPage,
          }}
          columns={[
            {
              title: t('threads.columns.thread'),
              render: (_, row) => (
                <Link to={`/threads/${row.thread_id}`}>
                  {row.subject || t('threads.noSubject')}
                </Link>
              ),
            },
            {
              title: t('assignments.result'),
              width: 108,
              render: (_, row) => (row.business_line ? t(`assignments.${row.business_line}`) : '—'),
            },
            { title: t('assignments.batch'), dataIndex: 'batch', width: 156 },
            {
              title: t('assignments.owner'),
              width: 124,
              render: (_, row) => names.get(row.assignee_id) ?? row.assignee_id,
            },
            {
              title: t('assignments.time'),
              width: 184,
              render: (_, row) => dayjs(row.assigned_at).format(t('threads.formats.dateTime')),
            },
            {
              title: t('threads.columns.status'),
              width: 108,
              render: (_, row) => <Status status={row.review_status} />,
            },
          ]}
        />
      )}
      {dialog === 'rename' && currentBatch && (
        <RenameDialog batch={currentBatch} onClose={() => setDialog(undefined)} />
      )}
      {dialog && dialog !== 'rename' && data && (
        <AssignmentDialog
          people={dialog === 'transfer' ? replacements : active}
          batches={data.batches}
          suggested={data.suggested_batch ?? ''}
          selectedBatch={filters.batch_id}
          transfers={dialog === 'transfer' ? selected.map((row) => row.id) : undefined}
          onClose={() => setDialog(undefined)}
          onDone={(next) => {
            setDialog(undefined);
            changeFilters(next);
          }}
        />
      )}
    </Panel>
  );
}

function RenameDialog({ batch, onClose }: { batch: AnnotationBatch; onClose: () => void }) {
  const { t } = useTranslation();
  const [name, setName] = useState(batch.name);
  const rename = useRenameBatch();
  const ready = !!name.trim() && name.trim() !== batch.name;
  const save = () => {
    if (ready && !rename.isPending)
      rename.mutate({ id: batch.id, name: name.trim() }, { onSuccess: onClose });
  };
  return (
    <Modal
      open
      centered
      title={t('assignments.rename')}
      onCancel={onClose}
      okText={t('assignments.saveName')}
      onOk={save}
      okButtonProps={{ disabled: !ready }}
      confirmLoading={rename.isPending}
    >
      <Input
        maxLength={100}
        aria-label={t('assignments.batchName')}
        value={name}
        onChange={(e) => setName(e.target.value)}
        onPressEnter={save}
      />
    </Modal>
  );
}

interface DialogProps {
  people: Person[];
  batches: AnnotationBatch[];
  suggested: string;
  selectedBatch?: number;
  transfers?: number[];
  onClose: () => void;
  onDone: (filters: Filters) => void;
}

function AssignmentDialog({
  people,
  batches,
  suggested,
  selectedBatch,
  transfers,
  onClose,
  onDone,
}: DialogProps) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const assign = useAllocate();
  const [append, setAppend] = useState(false);
  const [batchId, setBatchId] = useState(selectedBatch);
  const [initialName] = useState(suggested);
  const [name, setName] = useState(initialName);
  const [owners, setOwners] = useState<number[]>([]);
  const [ids, setIds] = useState<number[]>([]);
  const ready =
    owners.length > 0 &&
    (!!transfers || ((!append || !!batchId) && ids.length > 0 && ids.length <= LIMIT));
  const save = () => {
    const assignee_id = owners[0];
    if (!ready || assignee_id === undefined || assign.isPending) return;
    // Keep an untouched preview automatic. The server assigns a free number on submission.
    const group =
      append && batchId
        ? { batch_id: batchId }
        : { batch: name.trim() && name.trim() !== initialName ? name.trim() : undefined };
    assign.mutate(
      transfers
        ? { assignment_ids: transfers, assignee_id }
        : { ...group, assignee_ids: owners, thread_ids: ids },
      {
        onSuccess: ({ ids: created, batch }) => {
          const skipped = transfers ? 0 : owners.length * ids.length - created.length;
          if (created.length === 0) void message.info(t('assignments.duplicate'));
          else if (skipped > 0)
            void message.success(t('assignments.partial', { size: created.length, skipped }));
          else
            void message.success(
              t(transfers ? 'assignments.transferred' : 'assignments.created', {
                size: created.length,
              }),
            );
          onDone(transfers ? { assignee_id } : { batch_id: batch?.id });
        },
      },
    );
  };
  return (
    <Modal
      open
      centered
      title={t(transfers ? 'assignments.transfer' : 'assignments.new')}
      width={transfers ? 480 : 840}
      okText={t(transfers ? 'assignments.transfer' : 'assignments.assign')}
      okButtonProps={{ disabled: !ready }}
      confirmLoading={assign.isPending}
      onOk={save}
      onCancel={onClose}
    >
      <div className={styles.dialog}>
        {transfers ? (
          <Alert
            type="info"
            showIcon
            title={t('assignments.transferHint', { size: transfers.length })}
          />
        ) : (
          <div className={styles.batchControls}>
            <Radio.Group
              aria-label={t('assignments.batch')}
              buttonStyle="solid"
              value={append}
              onChange={(e) => setAppend(e.target.value as boolean)}
            >
              <Radio.Button value={false}>{t('assignments.newBatch')}</Radio.Button>
              <Radio.Button value={true} disabled={!batches.length}>
                {t('assignments.append')}
              </Radio.Button>
            </Radio.Group>
            {append ? (
              <Select
                showSearch={{ optionFilterProp: 'label' }}
                aria-label={t('assignments.existing')}
                placeholder={t('assignments.existing')}
                value={batchId}
                onChange={setBatchId}
                options={batches.map(({ id, name }) => ({ value: id, label: name }))}
              />
            ) : (
              <Input
                maxLength={100}
                aria-label={t('assignments.batchName')}
                placeholder={t('assignments.batchHint')}
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            )}
          </div>
        )}
        <Select
          mode={transfers ? undefined : 'multiple'}
          maxCount={transfers ? undefined : 20}
          showSearch={{ optionFilterProp: 'label' }}
          options={people}
          aria-label={t('assignments.owner')}
          placeholder={t(transfers ? 'assignments.pickNew' : 'assignments.pickPeople')}
          value={transfers ? owners[0] : owners}
          onChange={(next: number | number[]) => setOwners(Array.isArray(next) ? next : [next])}
        />
        {!transfers && <PickThreads ids={ids} onChange={setIds} />}
      </div>
    </Modal>
  );
}

function PickThreads({ ids, onChange }: { ids: number[]; onChange: (next: number[]) => void }) {
  const { t } = useTranslation();
  const [page, setPage] = useState(1);
  const [q, setQuery] = useState('');
  const [filters, setFilters] = useState<ThreadFilters>({});
  const threads = useLabelThreads(q, filters.status, page, filters.business_line);
  return (
    <>
      <div className={styles.pickerHeader}>
        <strong>{t('assignments.selectThreads')}</strong>
        {threads.data && <ResultSummary counts={threads.data.result_counts} />}
      </div>
      <div className={styles.controls}>
        <Input.Search
          allowClear
          maxLength={200}
          placeholder={t('labeling.search')}
          aria-label={t('labeling.search')}
          onSearch={(text) => {
            setQuery(text.trim());
            setPage(1);
          }}
        />
        <ConversationFilters
          filters={filters}
          onChange={(next) => {
            setFilters(next);
            setPage(1);
          }}
        />
        <span>{t('assignments.selected', { size: ids.length, limit: LIMIT })}</span>
        {!!ids.length && (
          <Button type="text" onClick={() => onChange([])}>
            {t('assignments.clear')}
          </Button>
        )}
      </div>
      {threads.error ? (
        <Retry error={threads.error} retry={() => void threads.refetch()} />
      ) : (
        <Table<LabelThread>
          rowKey="id"
          size="small"
          loading={threads.isPending}
          dataSource={threads.data?.items ?? []}
          locale={{ emptyText: t('labeling.empty') }}
          rowSelection={{
            preserveSelectedRowKeys: true,
            selectedRowKeys: ids,
            onChange: (next) => onChange(next.map(Number)),
          }}
          scroll={{ x: 500, y: 'min(340px, 38vh)' }}
          pagination={{
            current: page,
            pageSize: LABEL_PAGE_SIZE,
            total: threads.data?.total,
            showSizeChanger: false,
            onChange: setPage,
          }}
          columns={[
            {
              title: t('threads.columns.thread'),
              render: (_, row) => row.subject || t('threads.noSubject'),
            },
            {
              title: t('assignments.result'),
              width: 122,
              render: (_, row) => (row.business_line ? t(`assignments.${row.business_line}`) : '—'),
            },
            {
              title: t('threads.columns.status'),
              width: 120,
              render: (_, row) => <Status status={row.review_status} />,
            },
            {
              title: t('assignments.received'),
              width: 155,
              render: (_, row) =>
                row.last_customer_message_at
                  ? dayjs(row.last_customer_message_at).format('YYYY-MM-DD')
                  : '—',
            },
          ]}
        />
      )}
    </>
  );
}
