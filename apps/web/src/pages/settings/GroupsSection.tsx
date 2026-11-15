import { App, Form, Input, Modal, Switch, Table, Tooltip } from 'antd';
import type { TableColumnsType } from 'antd';
import dayjs from 'dayjs';
import { Pencil, Plus, Users } from 'lucide-react';
import type { ReactNode } from 'react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useIsAdmin } from '@/api/session';
import type { GroupInput, GroupItem } from '@/api/settings';
import { useCreateGroup, useGroups, useUpdateGroup } from '@/api/settings';
import { AdminButton } from '@/components/AdminButton';
import { ListEmpty } from '@/components/ListPanel';
import listStyles from '@/components/ListPanel.module.css';
import { Panel } from '@/components/Panel';

import { SectionError, SectionHead, SectionLoading } from './SettingsParts';
import styles from './SettingsPage.module.css';
import { cleanEmail } from './settingsState';
import { useSaveErrors } from './useSaveErrors';

/** A group being added, or the one being edited. */
type Editing = { group: GroupItem | null } | null;

export function GroupsSection() {
  const { t } = useTranslation();
  const groups = useGroups();
  const [editing, setEditing] = useState<Editing>(null);

  if (!groups.data) {
    return groups.error ? (
      <SectionError
        error={groups.error}
        onRetry={() => void groups.refetch()}
        retrying={groups.isFetching}
      />
    ) : (
      <SectionLoading cards={1} />
    );
  }

  const add = (
    <AdminButton
      type="primary"
      icon={<Plus size={15} />}
      onClick={() => setEditing({ group: null })}
    >
      {t('settings.groups.add')}
    </AdminButton>
  );

  return (
    <Panel index={0} className={styles.tableCard} aria-labelledby="settings-groups">
      <SectionHead
        id="settings-groups"
        title={t('settings.groups.title', { count: groups.data.length })}
        hint={t('settings.groups.hint')}
        mode="candidate"
        extra={groups.data.length > 0 && add}
      />
      <GroupTable
        groups={groups.data}
        onEdit={(group) => setEditing({ group })}
        empty={
          <ListEmpty
            icon={Users}
            title={t('settings.groups.empty')}
            hint={t('settings.groups.emptyHint')}
            action={add}
          />
        }
      />
      <GroupModal editing={editing} onClose={() => setEditing(null)} />
    </Panel>
  );
}

interface GroupTableProps {
  groups: GroupItem[];
  onEdit: (group: GroupItem) => void;
  empty: ReactNode;
}

function GroupTable({ groups, onEdit, empty }: GroupTableProps) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const admin = useIsAdmin();
  const toggle = useUpdateGroup();

  const setEnabled = (group: GroupItem, enabled: boolean) =>
    toggle.mutateAsync({ id: group.id, enabled }).then(
      () =>
        void message.success(
          t(enabled ? 'settings.groups.enabledDone' : 'settings.groups.disabledDone', {
            name: group.name,
          }),
        ),
      () => undefined,
    );

  const columns: TableColumnsType<GroupItem> = [
    {
      key: 'group',
      title: t('settings.groups.columns.group'),
      render: (_, group) => (
        <span className={styles.stack}>
          <strong>{group.name}</strong>
          <span className={styles.muted}>{group.address}</span>
        </span>
      ),
    },
    {
      key: 'listId',
      title: t('settings.groups.columns.listId'),
      width: 240,
      render: (_, group) =>
        group.list_id ? (
          <code className={styles.code}>{group.list_id}</code>
        ) : (
          <span className={styles.muted}>{t('settings.groups.noListId')}</span>
        ),
    },
    {
      key: 'enabled',
      title: t('settings.groups.columns.enabled'),
      width: 130,
      render: (_, group) => (
        <span className={styles.switchCell}>
          <Switch
            size="small"
            checked={group.enabled}
            disabled={!admin}
            loading={toggle.isPending && toggle.variables?.id === group.id}
            onChange={(checked) => void setEnabled(group, checked)}
            aria-label={t('settings.groups.toggle', { name: group.name })}
          />
          <span className={styles.muted}>
            {t(group.enabled ? 'settings.enabled' : 'settings.disabled')}
          </span>
        </span>
      ),
    },
    {
      key: 'updated',
      title: t('settings.groups.columns.updated'),
      width: 130,
      render: (_, group) => {
        const at = dayjs(group.updated_at);
        return (
          <Tooltip title={at.format(t('threads.formats.full'))}>
            <span className={styles.muted}>{at.format(t('threads.formats.day'))}</span>
          </Tooltip>
        );
      },
    },
    {
      key: 'actions',
      title: t('settings.columns.actions'),
      width: 100,
      align: 'end',
      render: (_, group) => (
        <AdminButton size="small" icon={<Pencil size={13} />} onClick={() => onEdit(group)}>
          {t('settings.edit')}
        </AdminButton>
      ),
    },
  ];

  if (groups.length === 0) return empty;
  return (
    <Table<GroupItem>
      className={listStyles.table}
      rowKey="id"
      columns={columns}
      dataSource={groups}
      pagination={false}
      scroll={{ x: 760 }}
      rowClassName={(group) => (group.enabled ? '' : (styles.mutedRow ?? ''))}
    />
  );
}

const GROUP_FIELDS = ['address', 'name', 'list_id'] as const;

interface GroupFormValues {
  address: string;
  name: string;
  list_id: string;
  enabled: boolean;
}

function GroupModal({ editing, onClose }: { editing: Editing; onClose: () => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [form] = Form.useForm<GroupFormValues>();
  const create = useCreateGroup({ silent: true });
  const update = useUpdateGroup({ silent: true });
  const onSaveError = useSaveErrors(form, GROUP_FIELDS, {
    address_taken: 'address',
    list_id_taken: 'list_id',
  });
  const group = editing?.group ?? null;
  const pending = create.isPending || update.isPending;

  const submit = (values: GroupFormValues) => {
    const input: GroupInput = {
      address: cleanEmail(values.address),
      name: values.name.trim(),
      list_id: values.list_id.trim() || null,
      enabled: values.enabled,
    };
    const saving = group
      ? update.mutateAsync({ id: group.id, ...input })
      : create.mutateAsync(input);
    return saving.then((saved) => {
      void message.success(
        t(group ? 'settings.groups.savedDone' : 'settings.groups.addedDone', { name: saved.name }),
      );
      onClose();
    }, onSaveError);
  };

  return (
    <Modal
      open={editing !== null}
      title={t(group ? 'settings.groups.editTitle' : 'settings.groups.addTitle')}
      okText={t(group ? 'settings.save' : 'settings.groups.add')}
      cancelText={t('list.cancel')}
      okButtonProps={{ loading: pending }}
      onOk={() => form.submit()}
      onCancel={onClose}
      destroyOnHidden
      width={520}
    >
      <p className={styles.modalNote}>{t('settings.groups.candidateNote')}</p>
      <Form<GroupFormValues>
        form={form}
        layout="vertical"
        requiredMark={false}
        disabled={pending}
        onFinish={(values) => void submit(values)}
        initialValues={{
          address: group?.address ?? '',
          name: group?.name ?? '',
          list_id: group?.list_id ?? '',
          enabled: group?.enabled ?? true,
        }}
      >
        <Form.Item
          name="name"
          label={t('settings.groups.fields.name')}
          rules={[
            { required: true, whitespace: true, message: t('settings.groups.fields.nameRequired') },
            { max: 200, message: t('errors.details.string_too_long') },
          ]}
        >
          <Input autoFocus placeholder={t('settings.groups.fields.namePlaceholder')} />
        </Form.Item>
        <Form.Item
          name="address"
          label={t('settings.groups.fields.address')}
          extra={t('settings.groups.fields.addressHint')}
          rules={[
            { required: true, message: t('settings.groups.fields.addressRequired') },
            { type: 'email', message: t('errors.details.invalid_email') },
          ]}
        >
          <Input inputMode="email" placeholder="sales@example.com" />
        </Form.Item>
        <Form.Item
          name="list_id"
          label={t('settings.groups.fields.listId')}
          extra={t('settings.groups.fields.listIdHint')}
          rules={[{ max: 255, message: t('errors.details.string_too_long') }]}
        >
          <Input placeholder="sales.example.com" />
        </Form.Item>
        <Form.Item
          name="enabled"
          label={t('settings.groups.fields.enabled')}
          valuePropName="checked"
          extra={t('settings.groups.fields.enabledHint')}
        >
          <Switch />
        </Form.Item>
      </Form>
    </Modal>
  );
}
