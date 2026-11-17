import { App, Form, Input, Modal, Popconfirm, Table, Tooltip } from 'antd';
import type { TableColumnsType } from 'antd';
import { Archive, ArrowDown, ArrowUp, Lock, Pencil, Plus } from 'lucide-react';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useIsAdmin } from '@/api/session';
import type { CategoryInput, CategoryItem, CategoryUpdate } from '@/api/settings';
import {
  CATEGORY_CODE,
  MAX_CATEGORY_CODE,
  MAX_CATEGORY_DESCRIPTION,
  MAX_CATEGORY_NAME,
  useArchiveCategory,
  useCategories,
  useCreateCategory,
  useReorderCategories,
  useUpdateCategory,
} from '@/api/settings';
import { AdminButton } from '@/components/AdminButton';
import listStyles from '@/components/ListPanel.module.css';
import { Panel } from '@/components/Panel';

import { SectionError, SectionHead, SectionLoading } from './SettingsParts';
import styles from './SettingsPage.module.css';
import { categoryState, codeOf, movedOrder } from './settingsState';
import { useSaveErrors } from './useSaveErrors';

/** A category being added, or the one being edited. */
type Editing = { category: CategoryItem | null } | null;

export function CategoriesSection() {
  const { t } = useTranslation();
  const categories = useCategories();
  const [editing, setEditing] = useState<Editing>(null);
  // A new key per opening gives the dialog a fresh form; closing keeps it for the animation.
  const [opened, setOpened] = useState(0);
  const open = (next: NonNullable<Editing>) => {
    setOpened((count) => count + 1);
    setEditing(next);
  };

  if (!categories.data) {
    return categories.error ? (
      <SectionError
        error={categories.error}
        onRetry={() => void categories.refetch()}
        retrying={categories.isFetching}
      />
    ) : (
      <SectionLoading cards={1} />
    );
  }

  const inCatalog = categories.data.filter((category) => !category.archived).length;
  return (
    <Panel index={0} className={styles.tableCard} aria-labelledby="settings-categories">
      <SectionHead
        id="settings-categories"
        title={t('settings.categories.title', { count: inCatalog })}
        hint={t('settings.categories.hint')}
        mode="candidate"
        extra={
          <AdminButton
            type="primary"
            icon={<Plus size={15} />}
            onClick={() => open({ category: null })}
          >
            {t('settings.categories.add')}
          </AdminButton>
        }
      />
      <CategoryTable categories={categories.data} onEdit={(category) => open({ category })} />
      <CategoryModal key={opened} editing={editing} onClose={() => setEditing(null)} />
    </Panel>
  );
}

interface CategoryTableProps {
  categories: CategoryItem[];
  onEdit: (category: CategoryItem) => void;
}

function CategoryTable({ categories, onEdit }: CategoryTableProps) {
  const { t, i18n } = useTranslation();
  const { message } = App.useApp();
  const admin = useIsAdmin();
  const reorder = useReorderCategories();
  const archive = useArchiveCategory();
  const chinese = i18n.language.startsWith('zh');
  const open = categories.filter((category) => !category.archived);
  const rows = [...open, ...categories.filter((category) => category.archived)];

  const move = (category: CategoryItem, step: -1 | 1) => {
    const ids = movedOrder(categories, category.id, step);
    if (ids) reorder.mutate(ids);
  };

  const confirmArchive = (category: CategoryItem) =>
    archive.mutateAsync(category.id).then(
      () => void message.success(t('settings.categories.archivedDone', { name: category.name })),
      () => undefined,
    );

  const columns: TableColumnsType<CategoryItem> = [
    {
      key: 'order',
      title: t('settings.categories.columns.order'),
      width: 96,
      render: (_, category) => {
        if (category.archived) return null;
        const position = open.indexOf(category);
        return (
          <span className={styles.orderButtons}>
            <AdminButton
              size="small"
              type="text"
              icon={<ArrowUp size={14} />}
              disabled={position === 0 || reorder.isPending}
              onClick={() => move(category, -1)}
              aria-label={t('settings.categories.moveUp', { name: category.name })}
            />
            <AdminButton
              size="small"
              type="text"
              icon={<ArrowDown size={14} />}
              disabled={position === open.length - 1 || reorder.isPending}
              onClick={() => move(category, 1)}
              aria-label={t('settings.categories.moveDown', { name: category.name })}
            />
          </span>
        );
      },
    },
    {
      key: 'category',
      title: t('settings.categories.columns.category'),
      width: 260,
      render: (_, category) => (
        <span className={styles.stack}>
          <span className={styles.categoryTitle}>
            <strong>{category.name}</strong>
            {category.reserved && (
              <Tooltip title={t('settings.categories.reservedHint')}>
                <span className={styles.reservedTag} tabIndex={0}>
                  <Lock size={11} aria-hidden="true" />
                  {t('settings.categories.reserved')}
                </span>
              </Tooltip>
            )}
          </span>
          {category.name_zh && <span className={styles.muted}>{category.name_zh}</span>}
          <code className={styles.code}>{category.code}</code>
        </span>
      ),
    },
    {
      key: 'description',
      title: t('settings.categories.columns.description'),
      render: (_, category) => {
        const [first, second] = chinese
          ? [category.description_zh, category.description_en]
          : [category.description_en, category.description_zh];
        const text = first || second;
        if (!text) {
          return <span className={styles.muted}>{t('settings.categories.noDescription')}</span>;
        }
        return (
          <Tooltip title={<span className={styles.preLine}>{text}</span>}>
            <span className={styles.description}>{text}</span>
          </Tooltip>
        );
      },
    },
    {
      key: 'state',
      title: t('settings.categories.columns.state'),
      width: 190,
      render: (_, category) => {
        const state = categoryState(category);
        return (
          <Tooltip title={t(`settings.categories.states.${state}Hint`)}>
            <span className={styles.categoryState} data-state={state} tabIndex={0}>
              <span className={styles.stateDot} aria-hidden="true" />
              {t(`settings.categories.states.${state}`)}
            </span>
          </Tooltip>
        );
      },
    },
    {
      key: 'actions',
      title: t('settings.columns.actions'),
      width: 190,
      align: 'end',
      render: (_, category) =>
        category.archived ? null : (
          <span className={styles.actions}>
            <AdminButton
              size="small"
              icon={<Pencil size={13} />}
              onClick={() => onEdit(category)}
              aria-label={t('settings.categories.edit', { name: category.name })}
            >
              {t('settings.edit')}
            </AdminButton>
            {!category.reserved && (
              <Popconfirm
                title={t('settings.categories.archiveTitle', { name: category.name })}
                description={
                  <span className={styles.confirm}>{t('settings.categories.archiveHint')}</span>
                }
                okText={t('settings.categories.archive')}
                okButtonProps={{ danger: true }}
                cancelText={t('list.cancel')}
                disabled={!admin}
                onConfirm={() => confirmArchive(category)}
              >
                <AdminButton
                  size="small"
                  danger
                  icon={<Archive size={13} />}
                  loading={archive.isPending && archive.variables === category.id}
                  aria-label={t('settings.categories.archiveOf', { name: category.name })}
                >
                  {t('settings.categories.archive')}
                </AdminButton>
              </Popconfirm>
            )}
          </span>
        ),
    },
  ];

  return (
    <Table<CategoryItem>
      className={listStyles.table}
      rowKey="id"
      columns={columns}
      dataSource={rows}
      pagination={false}
      scroll={{ x: 980 }}
      rowClassName={(category) => (category.archived ? (styles.mutedRow ?? '') : '')}
    />
  );
}

const CATEGORY_FIELDS = ['code', 'name', 'name_zh', 'description_en', 'description_zh'] as const;
const EDITABLE_FIELDS = ['name', 'name_zh', 'description_en', 'description_zh'] as const;

type CategoryFormValues = CategoryInput;

function formValuesOf(category: CategoryItem | null): CategoryFormValues {
  return {
    code: category?.code ?? '',
    name: category?.name ?? '',
    name_zh: category?.name_zh ?? '',
    description_en: category?.description_en ?? '',
    description_zh: category?.description_zh ?? '',
  };
}

/** The trimmed fields that differ from the category; Unclassified keeps its names. */
function changesOf(category: CategoryItem, values: CategoryFormValues): CategoryUpdate {
  const changes: CategoryUpdate = {};
  for (const field of EDITABLE_FIELDS) {
    if (category.reserved && (field === 'name' || field === 'name_zh')) continue;
    const value = values[field].trim();
    if (value !== category[field]) changes[field] = value;
  }
  return changes;
}

function CategoryModal({ editing, onClose }: { editing: Editing; onClose: () => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [form] = Form.useForm<CategoryFormValues>();
  const create = useCreateCategory({ silent: true });
  const update = useUpdateCategory({ silent: true });
  const category = editing?.category ?? null;
  const onSaveError = useSaveErrors(
    form,
    CATEGORY_FIELDS,
    category ? { category_exists: 'name' } : { category_exists: 'code', category_reserved: 'code' },
  );
  const pending = create.isPending || update.isPending;
  const reserved = category?.reserved ?? false;
  const suggested = useRef('');

  const submit = (values: CategoryFormValues) => {
    if (category) {
      const changes = changesOf(category, values);
      if (Object.keys(changes).length === 0) {
        onClose();
        return;
      }
      return update.mutateAsync({ id: category.id, ...changes }).then((saved) => {
        void message.success(t('settings.categories.savedDone', { name: saved.name }));
        onClose();
      }, onSaveError);
    }
    const input: CategoryInput = {
      code: values.code.trim(),
      name: values.name.trim(),
      name_zh: values.name_zh.trim(),
      description_en: values.description_en.trim(),
      description_zh: values.description_zh.trim(),
    };
    return create.mutateAsync(input).then((saved) => {
      void message.success(t('settings.categories.addedDone', { name: saved.name }));
      onClose();
    }, onSaveError);
  };

  // Follows the English name until the code is typed in by hand.
  const suggestCode = (changed: Partial<CategoryFormValues>) => {
    if (category || changed.name === undefined) return;
    if (form.getFieldValue('code') !== suggested.current) return;
    suggested.current = codeOf(changed.name);
    form.setFieldsValue({ code: suggested.current });
  };

  const nameRules = [
    { required: true, whitespace: true, message: t('settings.categories.fields.nameRequired') },
    { max: MAX_CATEGORY_NAME, message: t('errors.details.string_too_long') },
  ];

  return (
    <Modal
      open={editing !== null}
      title={t(category ? 'settings.categories.editTitle' : 'settings.categories.addTitle')}
      okText={t(category ? 'settings.save' : 'settings.categories.add')}
      cancelText={t('list.cancel')}
      okButtonProps={{ loading: pending }}
      onOk={() => form.submit()}
      onCancel={onClose}
      destroyOnHidden
      width={640}
    >
      <p className={styles.modalNote}>
        {t(category ? 'settings.categories.candidateNote' : 'settings.categories.newNote')}
      </p>
      {reserved && <p className={styles.modalNote}>{t('settings.categories.reservedNote')}</p>}
      <Form<CategoryFormValues>
        form={form}
        layout="vertical"
        requiredMark={false}
        disabled={pending}
        onFinish={(values) => void submit(values)}
        onValuesChange={suggestCode}
        initialValues={formValuesOf(category)}
      >
        <div className={styles.formRow}>
          <Form.Item name="name" label={t('settings.categories.fields.name')} rules={nameRules}>
            <Input
              autoFocus={!reserved}
              disabled={reserved}
              placeholder={t('settings.categories.fields.namePlaceholder')}
            />
          </Form.Item>
          <Form.Item
            name="name_zh"
            label={t('settings.categories.fields.nameZh')}
            rules={nameRules}
          >
            <Input
              disabled={reserved}
              placeholder={t('settings.categories.fields.nameZhPlaceholder')}
            />
          </Form.Item>
        </div>
        <Form.Item
          name="code"
          label={t('settings.categories.fields.code')}
          extra={t(
            category
              ? 'settings.categories.fields.codeFixed'
              : 'settings.categories.fields.codeHint',
          )}
          rules={[
            { required: true, message: t('settings.categories.fields.codeRequired') },
            { pattern: CATEGORY_CODE, message: t('settings.categories.fields.codeInvalid') },
            { max: MAX_CATEGORY_CODE, message: t('errors.details.string_too_long') },
          ]}
        >
          <Input disabled={category !== null} className={styles.code} placeholder="renewal" />
        </Form.Item>
        <Form.Item
          name="description_en"
          label={t('settings.categories.fields.descriptionEn')}
          extra={t('settings.categories.fields.descriptionHint')}
          rules={[{ max: MAX_CATEGORY_DESCRIPTION, message: t('errors.details.string_too_long') }]}
        >
          <Input.TextArea
            autoSize={{ minRows: 3, maxRows: 8 }}
            maxLength={MAX_CATEGORY_DESCRIPTION}
            showCount
          />
        </Form.Item>
        <Form.Item
          name="description_zh"
          label={t('settings.categories.fields.descriptionZh')}
          rules={[{ max: MAX_CATEGORY_DESCRIPTION, message: t('errors.details.string_too_long') }]}
        >
          <Input.TextArea
            autoSize={{ minRows: 3, maxRows: 8 }}
            maxLength={MAX_CATEGORY_DESCRIPTION}
            showCount
          />
        </Form.Item>
      </Form>
    </Modal>
  );
}
