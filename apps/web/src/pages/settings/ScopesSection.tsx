import { App, Button, Form, Input, Modal, Popconfirm, Select, Space, Table, Tag } from 'antd';
import { Pencil, Plus, ShieldCheck, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useCustomers } from '@/api/customers';
import type { ScopeInput, ScopeItem } from '@/api/scopes';
import { useDeleteScope, useSaveScope, useScopes, useScopeUsers } from '@/api/scopes';
import { useCategories, useGroups } from '@/api/settings';
import { ListEmpty } from '@/components/ListPanel';
import listStyles from '@/components/ListPanel.module.css';
import { Panel } from '@/components/Panel';

import { SectionError, SectionHead, SectionLoading } from './SettingsParts';
import styles from './SettingsPage.module.css';
import { useSaveErrors } from './useSaveErrors';

const FIELDS = ['name', 'group_ids', 'category_ids', 'customer_ids', 'user_ids'] as const;
type Dimension = Exclude<(typeof FIELDS)[number], 'name'>;

/** Scope membership grants access immediately and stays separate from processing settings. */
export function ScopesSection() {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const scopes = useScopes();
  const groups = useGroups();
  const categories = useCategories();
  const customers = useCustomers();
  const users = useScopeUsers();
  const remove = useDeleteScope();
  const [editing, setEditing] = useState<ScopeItem | 'new' | null>(null);
  const queries = [scopes, groups, categories, customers, users];
  const failed = queries.find((query) => query.error);
  if (failed)
    return (
      <SectionError
        error={failed.error}
        onRetry={() => void Promise.all(queries.map((q) => q.refetch()))}
        retrying={queries.some((q) => q.isFetching)}
      />
    );
  if (!scopes.data || !groups.data || !categories.data || !customers.data || !users.data)
    return <SectionLoading cards={1} />;

  const options: Record<Dimension, { value: number; label: string }[]> = {
    group_ids: groups.data.map((row) => ({
      value: row.id,
      label: `${row.name} · ${row.address}${row.enabled ? '' : ` (${t('settings.scopes.disabled')})`}`,
    })),
    category_ids: categories.data.map((row) => ({
      value: row.id,
      label: `${row.name}${row.archived ? ` (${t('settings.scopes.archived')})` : ''}`,
    })),
    customer_ids: customers.data.map((row) => ({ value: row.id, label: row.name })),
    user_ids: users.data.map((row) => ({
      value: row.id,
      label: `${row.name ? `${row.name} · ` : ''}${row.email} (${t(`user.roles.${row.role}`)})${row.enabled ? '' : ` (${t('settings.scopes.disabled')})`}`,
    })),
  };
  const label = (key: Dimension, id: number) =>
    options[key].find((option) => option.value === id)?.label ??
    t('settings.scopes.unknown', { id });
  const headings: Record<Dimension, string> = {
    group_ids: t('settings.scopes.groups'),
    category_ids: t('settings.scopes.categories'),
    customer_ids: t('settings.scopes.customers'),
    user_ids: t('settings.scopes.members'),
  };
  const add = (
    <Button type="primary" icon={<Plus size={15} />} onClick={() => setEditing('new')}>
      {t('settings.scopes.add')}
    </Button>
  );
  return (
    <Panel index={0} className={styles.tableCard} aria-labelledby="settings-scopes">
      <SectionHead
        id="settings-scopes"
        title={t('settings.scopes.title')}
        hint={t('settings.scopes.hint')}
        mode="now"
        extra={scopes.data.length > 0 && add}
      />
      {scopes.data.length === 0 ? (
        <ListEmpty
          icon={ShieldCheck}
          title={t('settings.scopes.empty')}
          hint={t('settings.scopes.emptyHint')}
          action={add}
        />
      ) : (
        <Table<ScopeItem>
          className={listStyles.table}
          rowKey="id"
          dataSource={scopes.data}
          pagination={false}
          scroll={{ x: 1000 }}
          columns={[
            { title: t('settings.scopes.name'), dataIndex: 'name', width: 160 },
            ...FIELDS.filter((key): key is Dimension => key !== 'name').map((key) => ({
              key,
              title: headings[key],
              width: 190,
              render: (_: unknown, scope: ScopeItem) =>
                scope[key].length > 0 ? (
                  <Space size={[4, 4]} wrap>
                    {scope[key].map((id) => (
                      <Tag key={id}>{label(key, id)}</Tag>
                    ))}
                  </Space>
                ) : (
                  <span className={styles.muted}>
                    {t(
                      key === 'user_ids'
                        ? 'settings.scopes.noMembers'
                        : 'settings.scopes.unlimited',
                    )}
                  </span>
                ),
            })),
            {
              title: t('settings.columns.actions'),
              width: 150,
              align: 'end',
              render: (_, scope) => (
                <Space>
                  <Button
                    size="small"
                    icon={<Pencil size={13} />}
                    onClick={() => setEditing(scope)}
                  >
                    {t('settings.edit')}
                  </Button>
                  <Popconfirm
                    title={t('settings.scopes.deleteTitle')}
                    description={t('settings.scopes.deleteHint')}
                    okText={t('settings.scopes.remove')}
                    cancelText={t('list.cancel')}
                    onConfirm={() => remove.mutateAsync(scope.id)}
                  >
                    <Button
                      size="small"
                      danger
                      icon={<Trash2 size={13} />}
                      loading={remove.isPending && remove.variables === scope.id}
                      aria-label={t('settings.scopes.remove')}
                    />
                  </Popconfirm>
                </Space>
              ),
            },
          ]}
        />
      )}
      {editing !== null && (
        <ScopeModal
          scope={editing === 'new' ? null : editing}
          options={options}
          headings={headings}
          onClose={() => setEditing(null)}
          onSaved={() => void message.success(t('settings.scopes.saved'))}
        />
      )}
    </Panel>
  );
}

function ScopeModal({
  scope,
  options,
  headings,
  onClose,
  onSaved,
}: {
  scope: ScopeItem | null;
  options: Record<Dimension, { value: number; label: string }[]>;
  headings: Record<Dimension, string>;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useTranslation();
  const [form] = Form.useForm<ScopeInput>();
  const save = useSaveScope();
  const onError = useSaveErrors(form, FIELDS, { scope_exists: 'name' });
  return (
    <Modal
      open
      title={t(scope ? 'settings.scopes.edit' : 'settings.scopes.add')}
      width={640}
      centered
      styles={{ body: { maxHeight: '65vh', overflowY: 'auto' } }}
      okText={t('settings.save')}
      cancelText={t('list.cancel')}
      okButtonProps={{ loading: save.isPending }}
      cancelButtonProps={{ disabled: save.isPending }}
      closable={!save.isPending}
      mask={{ closable: !save.isPending }}
      onOk={() => form.submit()}
      onCancel={onClose}
    >
      <p className={styles.modalNote}>{t('settings.scopes.rules')}</p>
      <Form<ScopeInput>
        form={form}
        layout="vertical"
        requiredMark={false}
        disabled={save.isPending}
        initialValues={
          scope ?? { name: '', group_ids: [], category_ids: [], customer_ids: [], user_ids: [] }
        }
        onFinish={(values) =>
          save
            .mutateAsync({
              ...values,
              name: values.name.trim(),
              ...(scope ? { id: scope.id } : {}),
            })
            .then(() => {
              onSaved();
              onClose();
            }, onError)
        }
      >
        <Form.Item
          name="name"
          label={t('settings.scopes.name')}
          rules={[
            { required: true, whitespace: true, message: t('settings.scopes.nameRequired') },
            { max: 200, message: t('errors.details.string_too_long') },
          ]}
        >
          <Input autoFocus maxLength={200} />
        </Form.Item>
        {FIELDS.filter((key): key is Dimension => key !== 'name').map((key) => (
          <Form.Item
            key={key}
            name={key}
            label={headings[key]}
            extra={
              key === 'user_ids' ? t('settings.scopes.membersHint') : t('settings.scopes.unlimited')
            }
            rules={[{ type: 'array', max: 200, message: t('errors.details.too_long') }]}
          >
            <Select
              aria-label={headings[key]}
              mode="multiple"
              allowClear
              showSearch
              optionFilterProp="label"
              options={options[key]}
              placeholder={t(
                key === 'user_ids' ? 'settings.scopes.noMembers' : 'settings.scopes.unlimited',
              )}
            />
          </Form.Item>
        ))}
        <p className={styles.modalNote}>{t('settings.scopes.adminHint')}</p>
      </Form>
    </Modal>
  );
}
