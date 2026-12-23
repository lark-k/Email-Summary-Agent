import { App, Button, Form, Input, Modal, Popconfirm, Select, Space, Table, Tooltip } from 'antd';
import { Pencil, Plus, UserRoundCheck, UserRoundCog, UserRoundX } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { useMe } from '@/api/session';
import type { UserRole } from '@/api/session';
import { useCreateUser, useUpdateUser, useUsers } from '@/api/users';
import type { UserItem } from '@/api/users';
import { ListEmpty } from '@/components/ListPanel';
import listStyles from '@/components/ListPanel.module.css';
import { Panel } from '@/components/Panel';
import { StatusTag } from '@/components/StatusTag';

import { SectionError, SectionHead, SectionLoading } from './SettingsParts';
import styles from './SettingsPage.module.css';
import { cleanEmail, isEmail, sectionSearch } from './settingsState';
import { useSaveErrors } from './useSaveErrors';

export function UsersSection() {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const me = useMe();
  const users = useUsers();
  const changeStatus = useUpdateUser();
  const [editing, setEditing] = useState<UserItem | 'new' | null>(null);

  if (!users.data) {
    return users.error ? (
      <SectionError
        error={users.error}
        onRetry={() => void users.refetch()}
        retrying={users.isFetching}
      />
    ) : (
      <SectionLoading cards={1} />
    );
  }

  const admins = users.data.filter((user) => user.enabled && user.role === 'admin');
  const lastAdminId = admins.length === 1 ? admins[0]?.id : undefined;
  const add = (
    <Button type="primary" icon={<Plus size={15} />} onClick={() => setEditing('new')}>
      {t('settings.users.add')}
    </Button>
  );
  const setEnabled = async (user: UserItem, enabled: boolean) => {
    await changeStatus.mutateAsync({ id: user.id, enabled });
    void message.success(
      t(enabled ? 'settings.users.enabledDone' : 'settings.users.disabledDone', {
        email: user.email,
      }),
    );
  };
  return (
    <Panel index={0} className={styles.tableCard} aria-labelledby="settings-users">
      <SectionHead
        id="settings-users"
        title={t('settings.sections.users.title')}
        hint={
          <>
            {t('settings.users.scopeHint')}{' '}
            <Link to={{ search: sectionSearch('scopes') }}>{t('settings.users.manageScopes')}</Link>
          </>
        }
        mode="now"
        extra={users.data.length > 0 && add}
      />
      {users.data.length === 0 ? (
        <ListEmpty
          icon={UserRoundCog}
          title={t('settings.users.empty')}
          hint={t('settings.users.emailHint')}
          action={add}
        />
      ) : (
        <Table<UserItem>
          className={listStyles.table}
          rowKey="id"
          dataSource={users.data}
          pagination={false}
          scroll={{ x: 760 }}
          rowClassName={(user) => (user.enabled ? '' : (styles.mutedRow ?? ''))}
          columns={[
            { title: t('settings.users.email'), dataIndex: 'email', width: 235 },
            {
              title: t('settings.users.name'),
              dataIndex: 'name',
              width: 130,
              render: (_, user) => user.name ?? <span className={styles.muted}>—</span>,
            },
            {
              title: t('settings.users.role'),
              width: 125,
              render: (_, user) => t(`user.roles.${user.role}`),
            },
            {
              title: t('settings.users.status'),
              width: 110,
              render: (_, user) => (
                <StatusTag tone={user.enabled ? 'success' : 'neutral'}>
                  {t(user.enabled ? 'settings.users.enabled' : 'settings.users.disabled')}
                </StatusTag>
              ),
            },
            {
              title: t('settings.columns.actions'),
              width: 160,
              align: 'end',
              render: (_, user) => {
                const action = user.enabled ? 'disable' : 'enable';
                const label = t(`settings.users.${action}`);
                const title = t(`settings.users.${action}User`, { email: user.email });
                const cannotDisable = user.enabled && user.id === me.data?.id;
                const StatusIcon = user.enabled ? UserRoundX : UserRoundCheck;
                const statusButton = (
                  <Button
                    size="small"
                    danger={user.enabled}
                    icon={<StatusIcon size={13} />}
                    aria-label={title}
                    disabled={cannotDisable || changeStatus.isPending}
                    loading={changeStatus.isPending && changeStatus.variables?.id === user.id}
                  >
                    {label}
                  </Button>
                );
                return (
                  <Space>
                    <Button
                      size="small"
                      icon={<Pencil size={13} />}
                      onClick={() => setEditing(user)}
                    >
                      {t('settings.edit')}
                    </Button>
                    {cannotDisable ? (
                      <Tooltip title={t('errors.details.cannot_disable_self')}>
                        <span tabIndex={0}>{statusButton}</span>
                      </Tooltip>
                    ) : (
                      <Popconfirm
                        key={action}
                        title={title}
                        description={t(`settings.users.${action}Hint`)}
                        okText={label}
                        okButtonProps={{ danger: user.enabled }}
                        cancelText={t('list.cancel')}
                        onConfirm={() => setEnabled(user, !user.enabled)}
                      >
                        {statusButton}
                      </Popconfirm>
                    )}
                  </Space>
                );
              },
            },
          ]}
        />
      )}
      {editing !== null && (
        <UserModal
          user={editing === 'new' ? null : editing}
          lastAdmin={editing !== 'new' && editing.id === lastAdminId}
          onClose={() => setEditing(null)}
        />
      )}
    </Panel>
  );
}

const USER_FIELDS = ['email', 'name', 'role'] as const;

interface UserFormValues {
  email: string;
  name: string;
  role: UserRole;
}

function UserModal({
  user,
  lastAdmin,
  onClose,
}: {
  user: UserItem | null;
  lastAdmin: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [form] = Form.useForm<UserFormValues>();
  const create = useCreateUser();
  const update = useUpdateUser(true);
  const onSaveError = useSaveErrors(form, USER_FIELDS, { user_email_taken: 'email' });
  const pending = create.isPending || update.isPending;

  const submit = (values: UserFormValues) => {
    const details = { name: values.name.trim() || null, role: values.role };
    const changes = user
      ? {
          ...(details.name !== user.name ? { name: details.name } : {}),
          ...(details.role !== user.role ? { role: details.role } : {}),
        }
      : {};
    if (user && Object.keys(changes).length === 0) {
      onClose();
      return;
    }
    const saving = user
      ? update.mutateAsync({ id: user.id, ...changes })
      : create.mutateAsync({ email: cleanEmail(values.email), ...details });
    return saving.then((saved) => {
      void message.success(
        t(user ? 'settings.users.savedDone' : 'settings.users.addedDone', { email: saved.email }),
      );
      onClose();
    }, onSaveError);
  };

  return (
    <Modal
      open
      title={t(user ? 'settings.users.edit' : 'settings.users.add')}
      width={520}
      okText={t(user ? 'settings.save' : 'settings.users.add')}
      cancelText={t('list.cancel')}
      okButtonProps={{ loading: pending }}
      cancelButtonProps={{ disabled: pending }}
      closable={!pending}
      keyboard={!pending}
      mask={{ closable: !pending }}
      onOk={() => form.submit()}
      onCancel={onClose}
    >
      <Form<UserFormValues>
        form={form}
        layout="vertical"
        requiredMark={false}
        disabled={pending}
        initialValues={{
          email: user?.email ?? '',
          name: user?.name ?? '',
          role: user?.role ?? 'viewer',
        }}
        onFinish={(values) => void submit(values)}
      >
        <Form.Item
          name="email"
          label={t('settings.users.email')}
          extra={user ? undefined : t('settings.users.emailHint')}
          rules={
            user
              ? []
              : [
                  { max: 320, message: t('errors.details.string_too_long') },
                  {
                    validator: (_, value: string) =>
                      isEmail(value)
                        ? Promise.resolve()
                        : Promise.reject(new Error(t('errors.details.invalid_email'))),
                  },
                ]
          }
        >
          <Input autoFocus={!user} inputMode="email" readOnly={!!user} maxLength={320} />
        </Form.Item>
        <Form.Item name="name" label={t('settings.users.name')}>
          <Input autoFocus={!!user} maxLength={200} />
        </Form.Item>
        <Form.Item
          name="role"
          label={t('settings.users.role')}
          extra={lastAdmin ? t('errors.details.last_admin') : t('settings.users.scopeHint')}
        >
          <Select<UserRole>
            aria-label={t('settings.users.role')}
            disabled={pending || lastAdmin}
            options={[
              { value: 'viewer', label: t('user.roles.viewer') },
              { value: 'annotator', label: t('user.roles.annotator') },
              { value: 'admin', label: t('user.roles.admin') },
            ]}
          />
        </Form.Item>
      </Form>
    </Modal>
  );
}
