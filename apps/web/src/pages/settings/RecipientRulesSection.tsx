import {
  Alert,
  App,
  Button,
  Drawer,
  Form,
  Input,
  Popconfirm,
  Segmented,
  Select,
  Switch,
  Table,
  Tag,
  Tooltip,
} from 'antd';
import type { TableColumnsType } from 'antd';
import { CalendarDays, CalendarRange, Mails, Pencil, Plus, Trash2 } from 'lucide-react';
import type { ReactNode } from 'react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useCustomers } from '@/api/customers';
import type { DigestLanguage, DigestPeriod } from '@/api/digests';
import { DIGEST_PERIODS } from '@/api/digests';
import { UNASSIGNED } from '@/api/overview';
import type { CustomerFilter } from '@/api/overview';
import { useIsAdmin } from '@/api/session';
import type { RecipientRuleInput, RecipientRuleItem } from '@/api/settings';
import {
  MAX_RECIPIENTS,
  MAX_RECIPIENT_RULE_SCOPE,
  useCategories,
  useCreateRecipientRule,
  useDeleteRecipientRule,
  useGroups,
  useRecipientRules,
  useUpdateRecipientRule,
} from '@/api/settings';
import { AdminButton } from '@/components/AdminButton';
import { ListEmpty } from '@/components/ListPanel';
import listStyles from '@/components/ListPanel.module.css';
import { Panel } from '@/components/Panel';

import { SectionError, SectionHead, SectionLoading } from './SettingsParts';
import styles from './SettingsPage.module.css';
import { cleanEmail, isEmail, uniqueValues } from './settingsState';
import { useSaveErrors } from './useSaveErrors';

const LANGUAGES: readonly DigestLanguage[] = ['en', 'zh-CN'];
const SHOWN_RECIPIENTS = 2;

type Editing = { rule: RecipientRuleItem | null } | null;

export function RecipientRulesSection() {
  const { t } = useTranslation();
  const rules = useRecipientRules();
  const [editing, setEditing] = useState<Editing>(null);

  if (!rules.data) {
    return rules.error ? (
      <SectionError
        error={rules.error}
        onRetry={() => void rules.refetch()}
        retrying={rules.isFetching}
      />
    ) : (
      <SectionLoading cards={1} />
    );
  }

  const add = (
    <AdminButton
      type="primary"
      icon={<Plus size={15} />}
      onClick={() => setEditing({ rule: null })}
    >
      {t('settings.rules.add')}
    </AdminButton>
  );

  return (
    <Panel index={0} className={styles.tableCard} aria-labelledby="settings-rules">
      <SectionHead
        id="settings-rules"
        title={t('settings.rules.title', { count: rules.data.length })}
        hint={t('settings.rules.hint')}
        mode="now"
        extra={rules.data.length > 0 && add}
      />
      <RuleTable
        rules={rules.data}
        onEdit={(rule) => setEditing({ rule })}
        empty={
          <ListEmpty
            icon={Mails}
            title={t('settings.rules.empty')}
            hint={t('settings.rules.emptyHint')}
            action={add}
          />
        }
      />
      <RuleDrawer editing={editing} onClose={() => setEditing(null)} />
    </Panel>
  );
}

interface RuleTableProps {
  rules: RecipientRuleItem[];
  onEdit: (rule: RecipientRuleItem) => void;
  empty: ReactNode;
}

function RuleTable({ rules, onEdit, empty }: RuleTableProps) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const admin = useIsAdmin();
  const categories = useCategories();
  const toggle = useUpdateRecipientRule();
  const remove = useDeleteRecipientRule();
  const categoryName = (code: string) =>
    categories.data?.find((category) => category.code === code)?.name ?? code;

  const setEnabled = (rule: RecipientRuleItem, enabled: boolean) =>
    toggle.mutateAsync({ id: rule.id, enabled }).then(
      () =>
        void message.success(
          t(enabled ? 'settings.rules.enabledDone' : 'settings.rules.disabledDone', {
            name: rule.name,
          }),
        ),
      () => undefined,
    );

  const confirmDelete = (rule: RecipientRuleItem) =>
    remove.mutateAsync(rule.id).then(
      () => void message.success(t('settings.rules.deletedDone', { name: rule.name })),
      () => undefined,
    );

  const columns: TableColumnsType<RecipientRuleItem> = [
    {
      key: 'rule',
      title: t('settings.rules.columns.rule'),
      render: (_, rule) => (
        <span className={styles.ruleCell}>
          <span className={styles.periodIcon} data-period={rule.period} aria-hidden="true">
            {rule.period === 'daily' ? <CalendarDays size={15} /> : <CalendarRange size={15} />}
          </span>
          <span className={styles.stack}>
            <strong>{rule.name}</strong>
            <span className={styles.muted}>
              {t(`digestPeriods.${rule.period}`)} · {t(`digestLanguages.${rule.language}`)}
            </span>
          </span>
        </span>
      ),
    },
    {
      key: 'scope',
      title: t('settings.rules.columns.scope'),
      width: 230,
      render: (_, rule) =>
        !rule.groups.length &&
        !rule.categories.length &&
        !rule.customers.length &&
        !rule.include_unassigned ? (
          <span className={styles.muted}>{t('settings.rules.everything')}</span>
        ) : (
          <span className={styles.scope}>
            {rule.groups.map((group) => (
              <Tag key={`group-${group.id}`} className={styles.scopeTag}>
                {group.name}
              </Tag>
            ))}
            {rule.categories.map(({ code, archived }) => (
              <Tag key={code} className={styles.scopeTag} color={archived ? 'warning' : undefined}>
                {archived
                  ? t('settings.rules.archivedCategory', { name: categoryName(code) })
                  : categoryName(code)}
              </Tag>
            ))}
            {rule.customers.map((customer) => (
              <Tag key={`customer-${customer.id}`} className={styles.scopeTag}>
                {customer.name}
              </Tag>
            ))}
            {rule.include_unassigned && (
              <Tag className={styles.scopeTag}>{t('customers.unassigned')}</Tag>
            )}
          </span>
        ),
    },
    {
      key: 'recipients',
      title: t('settings.rules.columns.recipients'),
      width: 250,
      render: (_, rule) => {
        const more = rule.recipients.length - SHOWN_RECIPIENTS;
        return (
          <Tooltip
            title={
              more > 0 ? <span className={styles.preLine}>{rule.recipients.join('\n')}</span> : null
            }
          >
            <span className={styles.stack}>
              {rule.recipients.slice(0, SHOWN_RECIPIENTS).map((email) => (
                <span key={email} className={styles.email}>
                  {email}
                </span>
              ))}
              {more > 0 && (
                <span className={styles.muted}>
                  {t('settings.rules.moreRecipients', { count: more })}
                </span>
              )}
            </span>
          </Tooltip>
        );
      },
    },
    {
      key: 'options',
      title: t('settings.rules.columns.options'),
      width: 130,
      render: (_, rule) =>
        rule.skip_if_empty ? (
          <Tag className={styles.optionTag}>{t('settings.rules.skipIfEmpty')}</Tag>
        ) : (
          <span className={styles.muted}>{t('settings.rules.alwaysSend')}</span>
        ),
    },
    {
      key: 'enabled',
      title: t('settings.rules.columns.enabled'),
      width: 110,
      render: (_, rule) => (
        <span className={styles.switchCell}>
          <Switch
            size="small"
            checked={rule.enabled}
            disabled={!admin}
            loading={toggle.isPending && toggle.variables?.id === rule.id}
            onChange={(checked) => void setEnabled(rule, checked)}
            aria-label={t('settings.rules.toggle', { name: rule.name })}
          />
          <span className={styles.muted}>
            {t(rule.enabled ? 'settings.enabled' : 'settings.disabled')}
          </span>
        </span>
      ),
    },
    {
      key: 'actions',
      title: t('settings.columns.actions'),
      width: 180,
      align: 'end',
      render: (_, rule) => (
        <span className={styles.actions}>
          <AdminButton size="small" icon={<Pencil size={13} />} onClick={() => onEdit(rule)}>
            {t('settings.edit')}
          </AdminButton>
          <Popconfirm
            title={t('settings.rules.deleteTitle', { name: rule.name })}
            description={<span className={styles.confirm}>{t('settings.rules.deleteHint')}</span>}
            okText={t('settings.delete')}
            okButtonProps={{ danger: true }}
            cancelText={t('list.cancel')}
            disabled={!admin}
            onConfirm={() => confirmDelete(rule)}
          >
            <AdminButton
              size="small"
              danger
              icon={<Trash2 size={13} />}
              loading={remove.isPending && remove.variables === rule.id}
              aria-label={t('settings.rules.delete', { name: rule.name })}
            />
          </Popconfirm>
        </span>
      ),
    },
  ];

  if (rules.length === 0) return empty;
  return (
    <Table<RecipientRuleItem>
      className={listStyles.table}
      rowKey="id"
      columns={columns}
      dataSource={rules}
      pagination={false}
      scroll={{ x: 1000 }}
      rowClassName={(rule) => (rule.enabled ? '' : (styles.mutedRow ?? ''))}
    />
  );
}

const RULE_FIELDS = [
  'name',
  'period',
  'group_ids',
  'categories',
  'customer_ids',
  'recipients',
  'language',
] as const;

interface RuleFormValues extends Omit<RecipientRuleInput, 'customer_ids' | 'include_unassigned'> {
  customer_ids: CustomerFilter[];
}

function formValuesOf(rule: RecipientRuleItem | null): RuleFormValues {
  return {
    name: rule?.name ?? '',
    period: rule?.period ?? 'daily',
    group_ids: rule?.groups.map((group) => group.id) ?? [],
    categories: rule?.categories.map((category) => category.code) ?? [],
    customer_ids: [
      ...(rule?.include_unassigned ? ([UNASSIGNED] as const) : []),
      ...(rule?.customers.map((customer) => customer.id) ?? []),
    ],
    recipients: rule?.recipients ?? [],
    language: rule?.language ?? 'en',
    skip_if_empty: rule?.skip_if_empty ?? false,
    enabled: rule?.enabled ?? true,
  };
}

function RuleDrawer({ editing, onClose }: { editing: Editing; onClose: () => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [form] = Form.useForm<RuleFormValues>();
  const groups = useGroups();
  const categories = useCategories();
  const customers = useCustomers();
  const create = useCreateRecipientRule({ silent: true });
  const update = useUpdateRecipientRule({ silent: true });
  const onSaveError = useSaveErrors(form, RULE_FIELDS);
  const rule = editing?.rule ?? null;
  const pending = create.isPending || update.isPending;
  const queries = [groups, categories, customers];
  const failed = queries.find((query) => !query.data && query.error);
  const selectedCategories = Form.useWatch('categories', form);
  const archivedCategories = (rule?.categories ?? []).filter(
    ({ code, archived }) => archived && selectedCategories?.includes(code),
  );
  const scopeLimit = {
    type: 'array' as const,
    max: MAX_RECIPIENT_RULE_SCOPE,
    message: t('errors.details.too_long'),
  };

  const submit = (values: RuleFormValues) => {
    const input: RecipientRuleInput = {
      ...values,
      name: values.name.trim(),
      customer_ids: values.customer_ids.filter((customer) => customer !== UNASSIGNED),
      include_unassigned: values.customer_ids.includes(UNASSIGNED),
    };
    const saving = rule ? update.mutateAsync({ id: rule.id, ...input }) : create.mutateAsync(input);
    return saving.then((saved) => {
      void message.success(
        t(rule ? 'settings.rules.savedDone' : 'settings.rules.addedDone', { name: saved.name }),
      );
      onClose();
    }, onSaveError);
  };

  return (
    <Drawer
      open={editing !== null}
      title={t(rule ? 'settings.rules.editTitle' : 'settings.rules.addTitle')}
      size={520}
      onClose={onClose}
      destroyOnHidden
      footer={
        <div className={styles.drawerFooter}>
          <Button onClick={onClose}>{t('list.cancel')}</Button>
          <Button
            type="primary"
            loading={pending}
            disabled={queries.some((query) => !query.data)}
            onClick={() => form.submit()}
          >
            {t(rule ? 'settings.save' : 'settings.rules.add')}
          </Button>
        </div>
      }
    >
      <p className={styles.modalNote}>{t('settings.rules.nowNote')}</p>
      {failed && (
        <SectionError
          error={failed.error}
          onRetry={() => void Promise.all(queries.map((query) => query.refetch()))}
          retrying={queries.some((query) => query.isFetching)}
        />
      )}
      <Form<RuleFormValues>
        form={form}
        layout="vertical"
        requiredMark={false}
        disabled={pending || !!failed}
        initialValues={formValuesOf(rule)}
        onFinish={(values) => void submit(values)}
      >
        <Form.Item
          name="name"
          label={t('settings.rules.fields.name')}
          rules={[
            { required: true, whitespace: true, message: t('settings.rules.fields.nameRequired') },
            { max: 200, message: t('errors.details.string_too_long') },
          ]}
        >
          <Input autoFocus placeholder={t('settings.rules.fields.namePlaceholder')} />
        </Form.Item>

        <div className={styles.formRow}>
          <Form.Item name="period" label={t('settings.rules.fields.period')}>
            <Segmented<DigestPeriod>
              block
              options={DIGEST_PERIODS.map((period) => ({
                value: period,
                label: t(`digestPeriods.${period}`),
              }))}
            />
          </Form.Item>
          <Form.Item name="language" label={t('settings.rules.fields.language')}>
            <Segmented<DigestLanguage>
              block
              options={LANGUAGES.map((language) => ({
                value: language,
                label: t(`digestLanguages.${language}`),
              }))}
            />
          </Form.Item>
        </div>

        <div className={styles.fieldGroup} role="group" aria-labelledby="rule-scope">
          <strong id="rule-scope" className={styles.fieldGroupTitle}>
            {t('settings.rules.fields.scope')}
          </strong>
          <p className={styles.fieldGroupHint}>{t('settings.rules.fields.scopeHint')}</p>
          <Form.Item name="group_ids" label={t('settings.rules.fields.group')} rules={[scopeLimit]}>
            <Select
              mode="multiple"
              allowClear
              loading={groups.isPending}
              placeholder={t('overview.filters.allGroups')}
              showSearch={{ optionFilterProp: 'label' }}
              options={groups.data?.map((group) => ({
                value: group.id,
                label: group.enabled
                  ? group.name
                  : t('overview.filters.disabledGroup', { name: group.name }),
              }))}
            />
          </Form.Item>
          <Form.Item
            name="categories"
            label={t('settings.rules.fields.category')}
            rules={[scopeLimit]}
            extra={
              archivedCategories.length > 0 && (
                <Alert type="warning" showIcon title={t('settings.rules.archivedHint')} />
              )
            }
          >
            <Select
              mode="multiple"
              allowClear
              loading={categories.isPending}
              placeholder={t('settings.rules.allCategories')}
              showSearch={{ optionFilterProp: 'label' }}
              options={categories.data
                ?.filter((category) => category.active && !category.archived)
                .map((category) => ({ value: category.code, label: category.name }))}
              labelRender={({ value, label }) => {
                const category = categories.data?.find((row) => row.code === value);
                const name = category?.name ?? String(value);
                return archivedCategories.some(({ code }) => code === value)
                  ? t('settings.rules.archivedCategory', { name })
                  : (label ?? name);
              }}
            />
          </Form.Item>
          <Form.Item
            name="customer_ids"
            label={t('settings.rules.fields.customer')}
            rules={[
              {
                validator: (_, values: CustomerFilter[]) =>
                  values.filter((value) => value !== UNASSIGNED).length > MAX_RECIPIENT_RULE_SCOPE
                    ? Promise.reject(new Error(scopeLimit.message))
                    : Promise.resolve(),
              },
            ]}
          >
            <Select
              mode="multiple"
              allowClear
              loading={customers.isPending}
              placeholder={t('settings.rules.allCustomers')}
              showSearch={{ optionFilterProp: 'label' }}
              options={[
                { value: UNASSIGNED, label: t('customers.unassigned') },
                ...(customers.data ?? []).map((customer) => ({
                  value: customer.id,
                  label: customer.name,
                })),
              ]}
            />
          </Form.Item>
        </div>

        <Form.Item
          name="recipients"
          label={t('settings.rules.fields.recipients')}
          extra={t('settings.rules.fields.recipientsHint', { max: MAX_RECIPIENTS })}
          normalize={(value: string[]) => uniqueValues(value, cleanEmail)}
          rules={[
            {
              validator: (_, value: string[] = []) => {
                if (value.length === 0) {
                  return Promise.reject(new Error(t('settings.rules.fields.recipientsRequired')));
                }
                const invalid = value.filter((email) => !isEmail(email));
                if (invalid.length > 0) {
                  return Promise.reject(
                    new Error(
                      t('settings.rules.fields.invalidRecipients', { values: invalid.join(', ') }),
                    ),
                  );
                }
                if (value.length > MAX_RECIPIENTS) {
                  return Promise.reject(
                    new Error(
                      t('settings.rules.fields.tooManyRecipients', { max: MAX_RECIPIENTS }),
                    ),
                  );
                }
                return Promise.resolve();
              },
            },
          ]}
        >
          <Select
            mode="tags"
            open={false}
            suffixIcon={null}
            tokenSeparators={[',', ' ', ';', '\n']}
            placeholder={t('settings.rules.fields.recipientsPlaceholder')}
            tagRender={({ value, label, closable, onClose }) => (
              <Tag
                className={styles.valueTag}
                data-invalid={isEmail(String(value)) ? undefined : true}
                closable={closable}
                onClose={onClose}
              >
                {label}
              </Tag>
            )}
          />
        </Form.Item>

        <div className={styles.switchList}>
          <SwitchField
            name="skip_if_empty"
            label={t('settings.rules.fields.skipIfEmpty')}
            hint={t('settings.rules.fields.skipIfEmptyHint')}
          />
          <SwitchField
            name="enabled"
            label={t('settings.rules.fields.enabled')}
            hint={t('settings.rules.fields.enabledHint')}
          />
        </div>
      </Form>
    </Drawer>
  );
}

function SwitchField({ name, label, hint }: { name: string; label: string; hint: string }) {
  return (
    <div className={styles.switchField}>
      <span className={styles.switchText}>
        <strong>{label}</strong>
        <span>{hint}</span>
      </span>
      <Form.Item name={name} valuePropName="checked" noStyle>
        <Switch aria-label={label} />
      </Form.Item>
    </div>
  );
}
