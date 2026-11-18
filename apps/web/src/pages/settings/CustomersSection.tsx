import {
  App,
  Button,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Switch,
  Table,
  Tag,
  Tooltip,
} from 'antd';
import type { TableColumnsType } from 'antd';
import dayjs from 'dayjs';
import { ArrowRight, Building2, Pencil, Plus, Trash2 } from 'lucide-react';
import type { ReactNode } from 'react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';

import type { AffectedThread, CustomerInput, CustomerItem } from '@/api/customers';
import {
  MAX_CUSTOMER_NAME,
  MAX_CUSTOMER_RULES,
  useCreateCustomer,
  useCustomers,
  useDeleteCustomer,
  usePreviewRules,
  useReassign,
  useUpdateCustomer,
} from '@/api/customers';
import { useIsAdmin } from '@/api/session';
import { AdminButton } from '@/components/AdminButton';
import { ListEmpty } from '@/components/ListPanel';
import listStyles from '@/components/ListPanel.module.css';
import { Panel } from '@/components/Panel';
import { CustomerTag } from '@/components/ThreadBadges';

import { SectionError, SectionHead, SectionLoading } from './SettingsParts';
import styles from './SettingsPage.module.css';
import type { CustomerChanges, CustomerFormValues } from './settingsState';
import {
  ADD_CUSTOMER_PARAM,
  cleanDomain,
  cleanEmail,
  customerChanges,
  customerInputOf,
  customerValuesOf,
  isDomain,
  isEmail,
  previewCounts,
  uniqueValues,
} from './settingsState';
import { useSaveErrors } from './useSaveErrors';

/** A customer being added, possibly with a name to start from, or the one being edited. */
type Editing = { customer: CustomerItem | null; name?: string } | null;

export function CustomersSection() {
  const { t } = useTranslation();
  const customers = useCustomers();
  const admin = useIsAdmin();
  const [search, setSearch] = useSearchParams();
  const suggested = search.get(ADD_CUSTOMER_PARAM);
  const [editing, setEditing] = useState<Editing>(() =>
    admin && suggested ? { customer: null, name: suggested } : null,
  );
  // A new key per opening gives the dialog a fresh form; closing keeps it for the animation.
  const [opened, setOpened] = useState(0);
  const open = (next: NonNullable<Editing>) => {
    setOpened((count) => count + 1);
    setEditing(next);
  };

  useEffect(() => {
    if (suggested === null) return;
    setSearch(
      (current) => {
        const next = new URLSearchParams(current);
        next.delete(ADD_CUSTOMER_PARAM);
        return next;
      },
      { replace: true },
    );
  }, [suggested, setSearch]);

  if (!customers.data) {
    return customers.error ? (
      <SectionError
        error={customers.error}
        onRetry={() => void customers.refetch()}
        retrying={customers.isFetching}
      />
    ) : (
      <SectionLoading cards={1} />
    );
  }

  const add = (
    <AdminButton type="primary" icon={<Plus size={15} />} onClick={() => open({ customer: null })}>
      {t('settings.customers.add')}
    </AdminButton>
  );

  return (
    <Panel index={0} className={styles.tableCard} aria-labelledby="settings-customers">
      <SectionHead
        id="settings-customers"
        title={t('settings.customers.title', { count: customers.data.length })}
        hint={t('settings.customers.hint')}
        mode="now"
        extra={customers.data.length > 0 && add}
      />
      <CustomerTable
        customers={customers.data}
        onEdit={(customer) => open({ customer })}
        empty={
          <ListEmpty
            icon={Building2}
            title={t('settings.customers.empty')}
            hint={t('settings.customers.emptyHint')}
            action={add}
          />
        }
      />
      <CustomerModal key={opened} editing={editing} onClose={() => setEditing(null)} />
    </Panel>
  );
}

const SHOWN_VALUES = 3;

function RuleValues({ values, none }: { values: string[]; none: string }) {
  const { t } = useTranslation();
  if (values.length === 0) return <span className={styles.muted}>{none}</span>;
  const rest = values.slice(SHOWN_VALUES);
  return (
    <span className={styles.scope}>
      {values.slice(0, SHOWN_VALUES).map((value) => (
        <Tag key={value} className={styles.scopeTag}>
          {value}
        </Tag>
      ))}
      {rest.length > 0 && (
        <Tooltip title={<span className={styles.preLine}>{rest.join('\n')}</span>}>
          <span className={styles.muted} tabIndex={0}>
            {t('settings.customers.more', { count: rest.length })}
          </span>
        </Tooltip>
      )}
    </span>
  );
}

interface CustomerTableProps {
  customers: CustomerItem[];
  onEdit: (customer: CustomerItem) => void;
  empty: ReactNode;
}

function CustomerTable({ customers, onEdit, empty }: CustomerTableProps) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const admin = useIsAdmin();
  const toggle = useUpdateCustomer();
  const remove = useDeleteCustomer();

  const setKey = (customer: CustomerItem, key: boolean) =>
    toggle.mutateAsync({ id: customer.id, key_customer: key }).then(
      () =>
        void message.success(
          t(key ? 'settings.customers.keyOnDone' : 'settings.customers.keyOffDone', {
            name: customer.name,
          }),
        ),
      () => undefined,
    );

  const confirmDelete = (customer: CustomerItem) =>
    remove.mutateAsync(customer.id).then(
      () => void message.success(t('settings.customers.deletedDone', { name: customer.name })),
      () => undefined,
    );

  const columns: TableColumnsType<CustomerItem> = [
    {
      key: 'customer',
      title: t('settings.customers.columns.customer'),
      width: 220,
      render: (_, customer) => (
        <CustomerTag
          assignment={{ customer, source: null, conflict: false, candidates: [] }}
          keyCustomer={customer.key_customer}
        />
      ),
    },
    {
      key: 'domains',
      title: t('settings.customers.columns.domains'),
      render: (_, customer) => (
        <RuleValues values={customer.domains} none={t('settings.customers.noDomains')} />
      ),
    },
    {
      key: 'emails',
      title: t('settings.customers.columns.emails'),
      render: (_, customer) => (
        <RuleValues values={customer.emails} none={t('settings.customers.noEmails')} />
      ),
    },
    {
      key: 'key',
      title: t('settings.customers.columns.key'),
      width: 130,
      render: (_, customer) => (
        <span className={styles.switchCell}>
          <Switch
            size="small"
            checked={customer.key_customer}
            disabled={!admin}
            loading={toggle.isPending && toggle.variables?.id === customer.id}
            onChange={(checked) => void setKey(customer, checked)}
            aria-label={t('settings.customers.toggleKey', { name: customer.name })}
          />
          <span className={styles.muted}>
            {t(customer.key_customer ? 'settings.customers.keyYes' : 'settings.customers.keyNo')}
          </span>
        </span>
      ),
    },
    {
      key: 'updated',
      title: t('settings.groups.columns.updated'),
      width: 120,
      render: (_, customer) => {
        const at = dayjs(customer.updated_at);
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
      width: 150,
      align: 'end',
      render: (_, customer) => (
        <span className={styles.actions}>
          <AdminButton
            size="small"
            icon={<Pencil size={13} />}
            onClick={() => onEdit(customer)}
            aria-label={t('settings.customers.edit', { name: customer.name })}
          >
            {t('settings.edit')}
          </AdminButton>
          <Popconfirm
            title={t('settings.customers.deleteTitle', { name: customer.name })}
            description={
              <span className={styles.confirm}>{t('settings.customers.deleteHint')}</span>
            }
            okText={t('settings.delete')}
            okButtonProps={{ danger: true }}
            cancelText={t('list.cancel')}
            disabled={!admin}
            onConfirm={() => confirmDelete(customer)}
          >
            <AdminButton
              size="small"
              danger
              icon={<Trash2 size={13} />}
              loading={remove.isPending && remove.variables === customer.id}
              aria-label={t('settings.customers.delete', { name: customer.name })}
            />
          </Popconfirm>
        </span>
      ),
    },
  ];

  if (customers.length === 0) return empty;
  return (
    <Table<CustomerItem>
      className={listStyles.table}
      rowKey="id"
      columns={columns}
      dataSource={customers}
      pagination={false}
      scroll={{ x: 960 }}
    />
  );
}

const CUSTOMER_FIELDS = ['name', 'domains', 'emails'] as const;

/** A rule change waiting for confirmation, with the threads it moves. */
interface Plan {
  input: CustomerInput;
  changes: CustomerChanges;
  affected: AffectedThread[];
}

const changed = (values: object) => Object.keys(values).length > 0;

function CustomerModal({ editing, onClose }: { editing: Editing; onClose: () => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [form] = Form.useForm<CustomerFormValues>();
  const create = useCreateCustomer({ silent: true });
  const update = useUpdateCustomer({ silent: true });
  const preview = usePreviewRules({ silent: true });
  const reassign = useReassign({ silent: true });
  const onSaveError = useSaveErrors(form, CUSTOMER_FIELDS, {
    name_taken: 'name',
    domain_taken: 'domains',
    email_taken: 'emails',
  });
  const [plan, setPlan] = useState<Plan | null>(null);
  // Created by an attempt whose rules failed to save; later attempts edit it.
  const [created, setCreated] = useState<CustomerItem | null>(null);
  const customer = created ?? editing?.customer ?? null;
  const pending = create.isPending || update.isPending || preview.isPending || reassign.isPending;

  const fail = (error: unknown) => {
    setPlan(null);
    onSaveError(error);
  };

  const save = async ({ input, changes }: Omit<Plan, 'affected'>) => {
    let target = customer;
    if (target === null) {
      target = await create.mutateAsync({ name: input.name, key_customer: input.key_customer });
      setCreated(target);
    } else if (changed(changes.details)) {
      await update.mutateAsync({ id: target.id, ...changes.details });
    }
    if (!changed(changes.rules)) {
      void message.success(
        t(editing?.customer ? 'settings.customers.savedDone' : 'settings.customers.addedDone', {
          name: input.name,
        }),
      );
    } else {
      const moved = await reassign.mutateAsync({ id: target.id, ...changes.rules });
      void message.success(
        moved.length > 0
          ? t('settings.customers.reassignedDone', { name: input.name, count: moved.length })
          : t('settings.customers.noHistoryDone', { name: input.name }),
      );
    }
    onClose();
  };

  const submit = (values: CustomerFormValues) => {
    const input = customerInputOf(values);
    const changes = customerChanges(customer, input);
    if (customer && !changed(changes.details) && !changed(changes.rules)) {
      onClose();
      return;
    }
    if (!changed(changes.rules)) return save({ input, changes }).catch(fail);
    const proposal = customer ? { id: customer.id, ...changes.rules } : { id: null, ...input };
    return preview
      .mutateAsync(proposal)
      .then((affected) => {
        if (affected.length === 0) return save({ input, changes });
        setPlan({ input, changes, affected });
      })
      .catch(fail);
  };

  const confirm = () => {
    if (plan) void save(plan).catch(fail);
  };

  const listRules = (kind: 'domain' | 'email') => ({
    validator: (_: unknown, value: string[] = []) => {
      const valid = kind === 'domain' ? isDomain : isEmail;
      const invalid = value.filter((item) => !valid(item));
      if (invalid.length > 0) {
        return Promise.reject(
          new Error(t(`settings.customers.fields.${kind}Invalid`, { values: invalid.join(', ') })),
        );
      }
      if (value.length > MAX_CUSTOMER_RULES) {
        return Promise.reject(
          new Error(t('settings.customers.fields.tooMany', { max: MAX_CUSTOMER_RULES })),
        );
      }
      return Promise.resolve();
    },
  });

  const tags = (valid: (value: string) => boolean, placeholder: string) => (
    <Select
      mode="tags"
      open={false}
      suffixIcon={null}
      tokenSeparators={[',', ' ', ';', '\n']}
      placeholder={placeholder}
      tagRender={({ value, label, closable, onClose: remove }) => (
        <Tag
          className={styles.valueTag}
          data-invalid={valid(String(value)) ? undefined : true}
          closable={closable}
          onClose={remove}
        >
          {label}
        </Tag>
      )}
    />
  );

  const title = plan
    ? t('settings.customers.preview.title')
    : t(editing?.customer ? 'settings.customers.editTitle' : 'settings.customers.addTitle');

  return (
    <Modal
      open={editing !== null}
      title={title}
      onCancel={onClose}
      destroyOnHidden
      width={plan ? 780 : 600}
      footer={
        plan ? (
          <div className={styles.drawerFooter}>
            <Button disabled={pending} onClick={() => setPlan(null)}>
              {t('settings.customers.preview.back')}
            </Button>
            <Button type="primary" loading={pending} onClick={confirm}>
              {t('settings.customers.preview.confirm', { count: plan.affected.length })}
            </Button>
          </div>
        ) : (
          <div className={styles.drawerFooter}>
            <Button onClick={onClose}>{t('list.cancel')}</Button>
            <Button type="primary" loading={pending} onClick={() => form.submit()}>
              {t(editing?.customer ? 'settings.save' : 'settings.customers.add')}
            </Button>
          </div>
        )
      }
    >
      <div hidden={plan !== null}>
        <p className={styles.modalNote}>{t('settings.customers.nowNote')}</p>
        <Form<CustomerFormValues>
          form={form}
          layout="vertical"
          requiredMark={false}
          disabled={pending}
          onFinish={(values) => void submit(values)}
          initialValues={customerValuesOf(editing?.customer ?? null, editing?.name)}
        >
          <Form.Item
            name="name"
            label={t('settings.customers.fields.name')}
            rules={[
              {
                required: true,
                whitespace: true,
                message: t('settings.customers.fields.nameRequired'),
              },
              { max: MAX_CUSTOMER_NAME, message: t('errors.details.string_too_long') },
            ]}
          >
            <Input autoFocus placeholder={t('settings.customers.fields.namePlaceholder')} />
          </Form.Item>
          <Form.Item
            name="domains"
            label={t('settings.customers.fields.domains')}
            extra={t('settings.customers.fields.domainsHint')}
            normalize={(value: string[]) => uniqueValues(value, cleanDomain)}
            rules={[listRules('domain')]}
          >
            {tags(isDomain, t('settings.customers.fields.domainsPlaceholder'))}
          </Form.Item>
          <Form.Item
            name="emails"
            label={t('settings.customers.fields.emails')}
            extra={t('settings.customers.fields.emailsHint')}
            normalize={(value: string[]) => uniqueValues(value, cleanEmail)}
            rules={[listRules('email')]}
          >
            {tags(isEmail, t('settings.customers.fields.emailsPlaceholder'))}
          </Form.Item>
          <div className={styles.switchList}>
            <div className={styles.switchField}>
              <span className={styles.switchText}>
                <strong>{t('settings.customers.fields.key')}</strong>
                <span>{t('settings.customers.fields.keyHint')}</span>
              </span>
              <Form.Item name="key_customer" valuePropName="checked" noStyle>
                <Switch aria-label={t('settings.customers.fields.key')} />
              </Form.Item>
            </div>
          </div>
        </Form>
      </div>
      {plan && (
        <ReassignPreview
          affected={plan.affected}
          customerId={customer?.id ?? null}
          name={plan.input.name}
        />
      )}
    </Modal>
  );
}

interface ReassignPreviewProps {
  affected: AffectedThread[];
  /** Null for a customer that is not saved yet. */
  customerId: number | null;
  name: string;
}

/** The threads a rule change moves, before and after, waiting for confirmation. */
function ReassignPreview({ affected, customerId, name }: ReassignPreviewProps) {
  const { t } = useTranslation();
  const counts = previewCounts(affected, customerId);
  const columns: TableColumnsType<AffectedThread> = [
    {
      key: 'thread',
      title: t('settings.customers.preview.thread'),
      render: (_, row) => (
        <Link to={`/threads/${row.id}`} target="_blank" className={styles.previewSubject}>
          {row.subject || t('threads.noSubject')}
        </Link>
      ),
    },
    {
      key: 'before',
      title: t('settings.customers.preview.before'),
      width: 200,
      render: (_, row) => <CustomerTag assignment={row.before} />,
    },
    {
      key: 'after',
      title: t('settings.customers.preview.after'),
      width: 230,
      render: (_, row) => (
        <span className={styles.previewAfter}>
          <ArrowRight size={13} aria-hidden="true" />
          <CustomerTag assignment={row.after} />
        </span>
      ),
    },
  ];
  return (
    <>
      <p className={styles.modalNote}>
        {t('settings.customers.preview.note', { count: affected.length, name })}
      </p>
      <ul className={styles.previewStats} aria-label={t('settings.customers.preview.summary')}>
        <li>
          <strong>{counts.gained}</strong>
          {t('settings.customers.preview.gained', { name })}
        </li>
        <li>
          <strong>{counts.lost}</strong>
          {t('settings.customers.preview.lost', { name })}
        </li>
        <li data-tone={counts.conflicts > 0 ? 'warning' : undefined}>
          <strong>{counts.conflicts}</strong>
          {t('settings.customers.preview.conflicts')}
        </li>
      </ul>
      <Table<AffectedThread>
        className={listStyles.table}
        size="small"
        rowKey="id"
        columns={columns}
        dataSource={affected}
        pagination={affected.length > PREVIEW_PAGE ? { pageSize: PREVIEW_PAGE } : false}
        scroll={{ x: 640 }}
      />
    </>
  );
}

const PREVIEW_PAGE = 8;
