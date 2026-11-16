import type { FormInstance } from 'antd';
import { App, Button, Form, InputNumber, Select, Tag, TimePicker } from 'antd';
import { Clock3, RotateCcw } from 'lucide-react';
import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import { useIsAdmin } from '@/api/session';
import type { GeneralField, GeneralSettings, GeneralValues } from '@/api/settings';
import {
  MAX_COMPANY_DOMAINS,
  MAX_RETENTION_DAYS,
  RETENTION_FIELDS,
  useGeneralSettings,
  useUpdateGeneral,
} from '@/api/settings';
import { AdminButton } from '@/components/AdminButton';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';

import { SectionError, SectionHead, SectionLoading } from './SettingsParts';
import styles from './SettingsPage.module.css';
import type { GeneralFormValues } from './settingsState';
import {
  CANDIDATE_FIELDS,
  cleanDomain,
  formValuesOf,
  generalChanges,
  isDomain,
  isSaved,
  timeLabel,
  uniqueValues,
} from './settingsState';
import { useSaveErrors } from './useSaveErrors';
import { useUnsavedGuard } from './useUnsavedGuard';

const FIELDS: readonly GeneralField[] = [
  'company_domains',
  'digest_send_time',
  ...RETENTION_FIELDS,
];

export function GeneralSection() {
  const general = useGeneralSettings();
  if (!general.data) {
    return general.error ? (
      <SectionError
        error={general.error}
        onRetry={() => void general.refetch()}
        retrying={general.isFetching}
      />
    ) : (
      <SectionLoading cards={3} />
    );
  }
  return <GeneralForm settings={general.data} />;
}

/**
 * `initialValues` are read once, so the form mounts with cached values and would keep them
 * after the refetch, e.g. once a rollback put other domains back. Unsaved edits stay.
 */
function useFollowServer(form: FormInstance<GeneralFormValues>, settings: GeneralSettings) {
  const shown = useRef(settings);
  useEffect(() => {
    if (shown.current === settings) return;
    const edited = Object.keys(generalChanges(shown.current, form.getFieldsValue())).length > 0;
    shown.current = settings;
    if (!edited) form.setFieldsValue(formValuesOf(settings));
  }, [form, settings]);
}

function GeneralForm({ settings }: { settings: GeneralSettings }) {
  const { t } = useTranslation();
  const format = useFormat();
  const { message } = App.useApp();
  const admin = useIsAdmin();
  const [form] = Form.useForm<GeneralFormValues>();
  const values = Form.useWatch((all: Partial<GeneralFormValues>) => all, form);
  const changes = generalChanges(settings, values ?? {});
  const changed = Object.keys(changes) as GeneralField[];
  const update = useUpdateGeneral({ silent: true });
  const reset = useUpdateGeneral({ silent: true });
  const onSaveError = useSaveErrors(form, FIELDS);
  useUnsavedGuard(changed.length > 0);
  useFollowServer(form, settings);

  const save = () =>
    form.validateFields().then(
      () =>
        update.mutateAsync(changes).then((result) => {
          form.setFieldsValue(formValuesOf(result));
          void message.success(
            t(
              changed.some((field) => CANDIDATE_FIELDS.includes(field))
                ? 'settings.general.savedCandidate'
                : 'settings.general.saved',
            ),
          );
        }, onSaveError),
      () => undefined,
    );

  const resetToDefault = (field: GeneralField) =>
    reset.mutateAsync({ [field]: null }).then((result) => {
      form.setFieldValue(field, formValuesOf(result)[field]);
      form.setFields([{ name: field, errors: [] }]);
      void message.success(t('settings.general.resetDone'));
    }, onSaveError);

  const days = (value: number) => t('settings.general.days', { count: value });
  const foot = (field: GeneralField, show: (defaults: GeneralValues) => string) => (
    <FieldFoot
      saved={isSaved(settings, field)}
      value={show(settings.defaults)}
      onReset={() => void resetToDefault(field)}
      resetting={reset.isPending && reset.variables?.[field] === null}
      admin={admin}
    />
  );

  return (
    <Form<GeneralFormValues>
      form={form}
      layout="vertical"
      requiredMark={false}
      initialValues={formValuesOf(settings)}
      disabled={!admin}
      className={styles.generalForm}
    >
      <Panel index={0} className={styles.card} aria-labelledby="settings-domains">
        <SectionHead
          id="settings-domains"
          title={t('settings.general.domains.title')}
          hint={t('settings.general.domains.hint')}
          mode="candidate"
        />
        <Form.Item
          name="company_domains"
          label={t('settings.general.domains.label')}
          normalize={(value: string[]) => uniqueValues(value, cleanDomain)}
          extra={foot('company_domains', (d) =>
            d.company_domains.length > 0 ? d.company_domains.join(', ') : t('settings.none'),
          )}
          rules={[
            {
              validator: (_, value: string[] = []) => {
                const invalid = value.filter((domain) => !isDomain(domain));
                if (invalid.length > 0) {
                  return Promise.reject(
                    new Error(
                      t('settings.general.domains.invalid', { values: invalid.join(', ') }),
                    ),
                  );
                }
                if (value.length > MAX_COMPANY_DOMAINS) {
                  return Promise.reject(
                    new Error(t('settings.general.domains.tooMany', { max: MAX_COMPANY_DOMAINS })),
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
            placeholder={t('settings.general.domains.placeholder')}
            tagRender={({ value, label, closable, onClose }) => (
              <Tag
                className={styles.valueTag}
                data-invalid={isDomain(String(value)) ? undefined : true}
                closable={closable}
                onClose={onClose}
              >
                {label}
              </Tag>
            )}
          />
        </Form.Item>
      </Panel>

      <Panel index={1} className={styles.card} aria-labelledby="settings-schedule">
        <SectionHead
          id="settings-schedule"
          title={t('settings.general.schedule.title')}
          hint={t('settings.general.schedule.hint')}
          mode="now"
        />
        <Form.Item
          label={t('settings.general.schedule.label')}
          extra={foot('digest_send_time', (d) => timeLabel(d.digest_send_time))}
        >
          <div className={styles.timeRow}>
            <Form.Item
              name="digest_send_time"
              noStyle
              rules={[{ required: true, message: t('settings.general.schedule.required') }]}
            >
              <TimePicker
                format="HH:mm"
                allowClear={false}
                needConfirm={false}
                suffixIcon={<Clock3 size={15} aria-hidden="true" />}
                aria-label={t('settings.general.schedule.label')}
                className={styles.timePicker}
              />
            </Form.Item>
            <span className={styles.timezone}>
              {t('settings.general.schedule.timezone', { timezone: settings.timezone })}
            </span>
          </div>
        </Form.Item>
      </Panel>

      <Panel index={2} className={styles.card} aria-labelledby="settings-retention">
        <SectionHead
          id="settings-retention"
          title={t('settings.general.retention.title')}
          hint={t('settings.general.retention.hint')}
          mode="now"
        />
        <div className={styles.retention}>
          {RETENTION_FIELDS.map((field) => (
            <Form.Item
              key={field}
              name={field}
              label={
                <span className={styles.retentionLabel}>
                  <strong>{t(`settings.general.retention.fields.${field}.label`)}</strong>
                  <span>{t(`settings.general.retention.fields.${field}.hint`)}</span>
                </span>
              }
              extra={foot(field, (d) => days(d[field]))}
              rules={[
                { required: true, message: t('settings.general.retention.required') },
                {
                  type: 'integer',
                  min: 1,
                  max: MAX_RETENTION_DAYS,
                  message: t('settings.general.retention.range', {
                    max: format.number(MAX_RETENTION_DAYS),
                  }),
                },
              ]}
            >
              <InputNumber
                min={1}
                max={MAX_RETENTION_DAYS}
                precision={0}
                suffix={t('settings.general.daysUnit')}
                className={styles.days}
              />
            </Form.Item>
          ))}
        </div>
      </Panel>

      <div className={styles.saveBar} data-dirty={changed.length > 0 || undefined}>
        <span className={styles.saveState}>
          {!admin
            ? t('settings.viewerHint')
            : changed.length > 0
              ? t('settings.general.unsaved', { count: changed.length })
              : t('settings.general.allSaved')}
        </span>
        <Button
          disabled={changed.length === 0 || update.isPending}
          onClick={() => form.setFieldsValue(formValuesOf(settings))}
        >
          {t('settings.general.discard')}
        </Button>
        <AdminButton
          type="primary"
          disabled={changed.length === 0}
          loading={update.isPending}
          onClick={() => void save()}
        >
          {t('settings.general.save')}
        </AdminButton>
      </div>
    </Form>
  );
}

interface FieldFootProps {
  saved: boolean;
  /** The environment value, ready to show. */
  value: string;
  onReset: () => void;
  resetting: boolean;
  admin: boolean;
}

/** Under a field: whether it follows the environment, and a way back to it. */
function FieldFoot({ saved, value, onReset, resetting, admin }: FieldFootProps) {
  const { t } = useTranslation();
  if (!saved) return <span className={styles.fieldFoot}>{t('settings.general.fromEnv')}</span>;
  return (
    <span className={styles.fieldFoot}>
      {t('settings.general.envDefault', { value })}
      {admin && (
        <Button
          type="link"
          size="small"
          className={styles.resetLink}
          icon={<RotateCcw size={12} />}
          loading={resetting}
          onClick={onReset}
        >
          {t('settings.general.reset')}
        </Button>
      )}
    </span>
  );
}
