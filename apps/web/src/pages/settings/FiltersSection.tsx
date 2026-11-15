import { App, Button, Form, Input, Popconfirm, Tooltip } from 'antd';
import type { LucideIcon } from 'lucide-react';
import { AtSign, Check, Globe, Lock, Pencil, Plus, Trash2, Type, X } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useIsAdmin } from '@/api/session';
import type { FilterItem, FilterList, FilterTarget } from '@/api/settings';
import {
  FILTER_LISTS,
  useCreateFilter,
  useDeleteFilter,
  useFilters,
  useUpdateFilter,
} from '@/api/settings';
import { AdminButton } from '@/components/AdminButton';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';

import { SectionError, SectionHead, SectionLoading } from './SettingsParts';
import styles from './SettingsPage.module.css';
import { cleanDomain, cleanEmail, isDomain, isEmail } from './settingsState';
import { useSaveErrors } from './useSaveErrors';

const ICONS: Record<FilterTarget, LucideIcon> = { sender: AtSign, domain: Globe, keyword: Type };
const MAX_VALUE = 320;
const VALUE_FIELDS = ['value'] as const;
const CONFLICTS = { entry_exists: 'value' } as const;

/** The value as the API stores it, so a repeat is caught before saving. */
function cleanValue(target: FilterTarget, value: string): string {
  if (target === 'sender') return cleanEmail(value);
  if (target === 'domain') return cleanDomain(value);
  return value.trim();
}

export function FiltersSection() {
  const { t } = useTranslation();
  const filters = useFilters();

  if (!filters.data) {
    return filters.error ? (
      <SectionError
        error={filters.error}
        onRetry={() => void filters.refetch()}
        retrying={filters.isFetching}
      />
    ) : (
      <SectionLoading cards={2} />
    );
  }

  return (
    <Panel index={0} className={styles.card} aria-labelledby="settings-filters">
      <SectionHead
        id="settings-filters"
        title={t('settings.filters.title')}
        hint={t('settings.filters.hint')}
        mode="candidate"
      />
      <div className={styles.filterGrid}>
        {FILTER_LISTS.map((list) => (
          <FilterEntries
            key={list.key}
            list={list}
            items={filters.data.filter((i) => i.action === list.action && i.target === list.target)}
          />
        ))}
      </div>
    </Panel>
  );
}

interface FilterEntriesProps {
  list: FilterList;
  items: FilterItem[];
}

function FilterEntries({ list, items }: FilterEntriesProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const admin = useIsAdmin();
  const [editingId, setEditingId] = useState<number | null>(null);
  const { key, action, target } = list;
  const Icon = ICONS[target];
  const headingId = `filters-${key}`;

  return (
    <section className={styles.filterList} data-action={action} aria-labelledby={headingId}>
      <header className={styles.filterHead}>
        <span className={styles.filterIcon} aria-hidden="true">
          <Icon size={15} />
        </span>
        <div className={styles.filterTitle}>
          <h3 id={headingId}>
            {t(`settings.filters.lists.${key}.title`)}
            <span className={styles.filterCount}>{format.number(items.length)}</span>
          </h3>
          <p>{t(`settings.filters.lists.${key}.hint`)}</p>
        </div>
      </header>
      {items.length === 0 ? (
        <p className={styles.filterEmpty}>{t('settings.filters.empty')}</p>
      ) : (
        <ul className={styles.filterEntries} aria-label={t(`settings.filters.lists.${key}.title`)}>
          {items.map((item) =>
            item.id !== null && item.id === editingId ? (
              <EditEntry
                key={item.id}
                item={item}
                items={items}
                onDone={() => setEditingId(null)}
              />
            ) : (
              <Entry
                key={item.id ?? `env:${item.value}`}
                item={item}
                admin={admin}
                onEdit={() => setEditingId(item.id)}
              />
            ),
          )}
        </ul>
      )}
      <AddEntry list={list} items={items} admin={admin} />
    </section>
  );
}

function Entry({ item, admin, onEdit }: { item: FilterItem; admin: boolean; onEdit: () => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const remove = useDeleteFilter();
  const environment = item.source === 'environment';

  const confirmDelete = () =>
    remove.mutateAsync(item.id!).then(
      () => void message.success(t('settings.filters.deletedDone', { value: item.value })),
      () => undefined,
    );

  return (
    <li className={styles.entry} data-source={item.source}>
      <span className={styles.entryValue}>{item.value}</span>
      {environment ? (
        <Tooltip title={t('settings.filters.environmentHint')}>
          <span className={styles.envTag} tabIndex={0}>
            <Lock size={11} aria-hidden="true" />
            {t('settings.filters.environment')}
          </span>
        </Tooltip>
      ) : (
        admin && (
          <span className={styles.entryActions}>
            <Tooltip title={t('settings.edit')}>
              <Button
                type="text"
                size="small"
                icon={<Pencil size={13} />}
                aria-label={t('settings.filters.edit', { value: item.value })}
                onClick={onEdit}
              />
            </Tooltip>
            <Popconfirm
              title={t('settings.filters.deleteTitle', { value: item.value })}
              okText={t('settings.delete')}
              okButtonProps={{ danger: true }}
              cancelText={t('list.cancel')}
              onConfirm={confirmDelete}
            >
              <Button
                type="text"
                size="small"
                danger
                icon={<Trash2 size={13} />}
                loading={remove.isPending}
                aria-label={t('settings.filters.delete', { value: item.value })}
              />
            </Popconfirm>
          </span>
        )
      )}
    </li>
  );
}

interface ValueForm {
  value: string;
}

/** Checks a value before saving: its format, and that the list does not have it yet. */
function useValueRules(target: FilterTarget, items: FilterItem[], except?: FilterItem) {
  const { t } = useTranslation();
  return [
    { required: true, whitespace: true, message: t(`settings.filters.required.${target}`) },
    { max: MAX_VALUE, message: t('errors.details.string_too_long') },
    {
      validator: (_: unknown, raw = '') => {
        const value = cleanValue(target, String(raw));
        if (!value) return Promise.resolve();
        if (target === 'sender' && !isEmail(value)) {
          return Promise.reject(new Error(t('errors.details.invalid_email')));
        }
        if (target === 'domain' && !isDomain(value)) {
          return Promise.reject(new Error(t('errors.details.invalid_domain')));
        }
        const same = (other: string) =>
          target === 'keyword' ? other.toLowerCase() === value.toLowerCase() : other === value;
        if (items.some((item) => item !== except && same(item.value))) {
          return Promise.reject(new Error(t('errors.details.entry_exists')));
        }
        return Promise.resolve();
      },
    },
  ];
}

function AddEntry({ list, items, admin }: FilterEntriesProps & { admin: boolean }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [form] = Form.useForm<ValueForm>();
  const create = useCreateFilter({ silent: true });
  const onSaveError = useSaveErrors(form, VALUE_FIELDS, CONFLICTS);
  const { key, action, target } = list;
  const rules = useValueRules(target, items);

  const submit = ({ value }: ValueForm) =>
    create.mutateAsync({ action, target, value: cleanValue(target, value) }).then((entry) => {
      form.resetFields();
      void message.success(t('settings.filters.addedDone', { value: entry.value }));
    }, onSaveError);

  return (
    <Form<ValueForm>
      form={form}
      className={styles.addEntry}
      disabled={!admin || create.isPending}
      onFinish={(values) => void submit(values)}
    >
      <Form.Item name="value" rules={rules} validateTrigger="onSubmit" className={styles.addField}>
        <Input
          size="middle"
          placeholder={t(`settings.filters.placeholder.${target}`)}
          aria-label={t('settings.filters.addTo', {
            list: t(`settings.filters.lists.${key}.title`),
          })}
          onChange={() => form.setFields([{ name: 'value', errors: [] }])}
        />
      </Form.Item>
      <AdminButton htmlType="submit" icon={<Plus size={14} />} loading={create.isPending}>
        {t('settings.filters.add')}
      </AdminButton>
    </Form>
  );
}

interface EditEntryProps {
  item: FilterItem;
  items: FilterItem[];
  onDone: () => void;
}

function EditEntry({ item, items, onDone }: EditEntryProps) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [form] = Form.useForm<ValueForm>();
  const update = useUpdateFilter({ silent: true });
  const onSaveError = useSaveErrors(form, VALUE_FIELDS, CONFLICTS);
  const rules = useValueRules(item.target, items, item);

  const submit = ({ value }: ValueForm) => {
    const cleaned = cleanValue(item.target, value);
    if (cleaned === item.value) {
      onDone();
      return;
    }
    void update.mutateAsync({ id: item.id!, value: cleaned }).then((entry) => {
      void message.success(t('settings.filters.savedDone', { value: entry.value }));
      onDone();
    }, onSaveError);
  };

  return (
    <li className={styles.entry} data-editing>
      <Form<ValueForm>
        form={form}
        className={styles.editEntry}
        initialValues={{ value: item.value }}
        disabled={update.isPending}
        onFinish={submit}
      >
        <Form.Item
          name="value"
          rules={rules}
          validateTrigger="onSubmit"
          className={styles.addField}
        >
          <Input
            size="small"
            autoFocus
            aria-label={t('settings.filters.edit', { value: item.value })}
            onKeyDown={(event) => event.key === 'Escape' && onDone()}
            onChange={() => form.setFields([{ name: 'value', errors: [] }])}
          />
        </Form.Item>
        <Tooltip title={t('settings.save')}>
          <Button
            type="text"
            size="small"
            htmlType="submit"
            icon={<Check size={14} />}
            loading={update.isPending}
            aria-label={t('settings.save')}
          />
        </Tooltip>
        <Tooltip title={t('list.cancel')}>
          <Button
            type="text"
            size="small"
            icon={<X size={14} />}
            aria-label={t('list.cancel')}
            onClick={onDone}
          />
        </Tooltip>
      </Form>
    </li>
  );
}
