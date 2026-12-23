import { App, Button, Checkbox, Form, Input, InputNumber, Select } from 'antd';
import { GitBranch, ShieldCheck } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { Workflow, WorkflowModel, Workflows, WorkflowSettings } from '@/api/settings';
import { useCategories, useUpdateWorkflows, useWorkflows } from '@/api/settings';
import { LICENSE_INTENTS } from '@/api/threads';
import { Panel } from '@/components/Panel';
import { useCurrentLanguage } from '@/i18n/useLanguage';

import { SectionError, SectionHead, SectionLoading } from './SettingsParts';
import styles from './SettingsPage.module.css';
import { useUnsavedGuard } from './useUnsavedGuard';

const counts = { single: 1, fallback: 2, top3: 2, vote: 3 };
const providers = ['f94', 'gliner', 'llm'] as const;
const isDemoModel = (model: WorkflowModel) =>
  model.provider === 'llm' && model.version === 'fake-keywords';
const isDemo = (flow: Workflow) => flow.strategy === 'single' && flow.models.every(isDemoModel);

export function ClassificationSection() {
  const settings = useWorkflows();
  if (!settings.data) {
    return settings.error ? (
      <SectionError
        error={settings.error}
        retrying={settings.isFetching}
        onRetry={() => void settings.refetch()}
      />
    ) : (
      <SectionLoading />
    );
  }
  return <WorkflowForm settings={settings.data} />;
}

function WorkflowForm({ settings }: { settings: WorkflowSettings }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const update = useUpdateWorkflows();
  const [draft, setDraft] = useState<Workflows>();
  const working = settings.working;
  const value = draft ?? working;
  const dirty = JSON.stringify(value) !== JSON.stringify(working);
  const pending = JSON.stringify(settings.working) !== JSON.stringify(settings.active);
  const standardActive = JSON.stringify(settings.active) === JSON.stringify(settings.defaults);
  const demoActive = isDemo(settings.active.platform) && isDemo(settings.active.license);
  const status = pending
    ? 'workflow.pending'
    : standardActive
      ? 'workflow.active'
      : demoActive
        ? 'workflow.demoActive'
        : 'workflow.customActive';
  useUnsavedGuard(dirty);
  const valid = Object.values(value).every(
    (flow) =>
      flow.models.every(
        (m) =>
          m.languages.length > 0 &&
          m.version.trim() &&
          (m.provider !== 'f94' || /^[a-f0-9]{64}$/.test(m.version)) &&
          !/[^\t\n\r -~]/.test(m.prompt),
      ) &&
      (flow.strategy !== 'vote' ||
        new Set(flow.models.map((m) => m.provider + '/' + m.version)).size === 3),
  );
  return (
    <>
      <div className={styles.banner} data-pending={pending || undefined} role="status">
        <span className={styles.bannerIcon} aria-hidden="true">
          {pending ? <GitBranch size={18} /> : <ShieldCheck size={18} />}
        </span>
        <div className={styles.bannerText}>
          <strong>{t(status)}</strong>
          <p>{t(demoActive ? 'workflow.demoScope' : 'workflow.scope')}</p>
        </div>
      </div>
      {(['platform', 'license'] as const).map((task, index) => {
        const flow = value[task];
        const standard = JSON.stringify(flow) === JSON.stringify(settings.defaults[task]);
        const scheme = t(task === 'platform' ? 'workflow.ensemble' : 'workflow.lr');
        const offline = t(task === 'platform' ? 'workflow.demoPlatform' : 'workflow.demoLicense');
        const modelName = (model: WorkflowModel) => {
          if (isDemoModel(model)) return offline;
          if (model.provider === 'f94') return scheme;
          return model.provider === 'gliner' ? 'GLiNER' : 'LLM';
        };
        return (
          <Panel key={task} index={index + 1}>
            <SectionHead
              id={task}
              title={t(`workflow.${task}`)}
              hint={
                isDemo(flow)
                  ? t(
                      task === 'platform'
                        ? 'workflow.demoPlatformHint'
                        : 'workflow.demoLicenseHint',
                    )
                  : t(task === 'platform' ? 'workflow.platformHint' : 'workflow.licenseHint')
              }
              extra={
                !standard && (
                  <Button
                    size="small"
                    onClick={() => setDraft({ ...value, [task]: settings.defaults[task] })}
                  >
                    {t('workflow.reset')}
                  </Button>
                )
              }
            />
            <strong className={styles.fieldGroupTitle}>
              {standard
                ? scheme
                : isDemo(flow)
                  ? offline
                  : t('workflow.custom', {
                      models: flow.models.map(modelName).join(' + '),
                    })}
            </strong>
            <details className={styles.advanced}>
              <summary>{t('workflow.advanced')}</summary>
              <p className={styles.fieldGroupHint}>{t('workflow.advancedHint')}</p>
              {task === 'license' && flow.models.some((m) => m.provider === 'f94') && (
                <p className={styles.fieldGroupHint}>{t('workflow.licenseRule')}</p>
              )}
              <WorkflowFields
                task={task}
                flow={flow}
                defaultModel={settings.defaults[task].models[0]!}
                onChange={(changes) =>
                  setDraft({ ...value, [task]: { ...value[task], ...changes } })
                }
              />
            </details>
          </Panel>
        );
      })}
      {!valid && (
        <div role="alert" className={styles.sectionHint}>
          {t('workflow.invalid')}
        </div>
      )}
      {dirty && (
        <div className={styles.actions}>
          <Button disabled={!dirty || update.isPending} onClick={() => setDraft(undefined)}>
            {t('workflow.cancel')}
          </Button>
          <Button
            type="primary"
            disabled={!dirty || !valid}
            loading={update.isPending}
            onClick={() =>
              update.mutate(value, {
                onSuccess: () => {
                  setDraft(undefined);
                  void message.success(t('workflow.saved'));
                },
              })
            }
          >
            {t('workflow.save')}
          </Button>
        </div>
      )}
    </>
  );
}

function WorkflowFields({
  task,
  flow,
  defaultModel,
  onChange,
}: {
  task: keyof Workflows;
  flow: Workflow;
  defaultModel: WorkflowModel;
  onChange: (changes: Partial<Workflow>) => void;
}) {
  const { t } = useTranslation();
  const language = useCurrentLanguage();
  const categories = useCategories();
  const platform = task === 'platform';
  const options = platform
    ? (categories.data ?? [])
        .filter((c) => !c.archived && !c.reserved)
        .map((c) => ({
          value: c.code,
          label: (language === 'zh-CN' && c.name_zh) || c.name,
        }))
    : LICENSE_INTENTS.filter((code) => code !== 'unclassified').map((code) => ({
        value: code,
        label: t(`routing.intent.${code}`),
      }));
  const changeModel = (index: number, changes: Partial<WorkflowModel>) => {
    onChange({
      models: flow.models.map((m, i) =>
        i === index
          ? {
              ...m,
              ...((changes.provider || changes.version !== undefined) && { registered: undefined }),
              ...changes,
            }
          : m,
      ),
    });
  };
  function selectStrategy(strategy: Workflow['strategy']) {
    const models = Array.from({ length: counts[strategy] }, (_, index) => {
      const current = flow.models[index];
      if (current && !(strategy === 'top3' && index === 1 && current.provider === 'f94'))
        return current;
      return {
        ...defaultModel,
        provider: index === 2 ? ('gliner' as const) : ('llm' as const),
        version: '',
      };
    });
    onChange({ strategy, models });
  }
  function threshold(
    field: 'thresholds' | 'probability_thresholds',
    code: string,
    value: number | null,
  ) {
    const next = { ...flow[field] };
    if (value === null) delete next[code];
    else next[code] = value;
    onChange({ [field]: next });
  }
  const showRaw = !platform && flow.models.some((m) => m.provider === 'f94');
  const showProbability = platform || flow.models.some((m) => m.provider !== 'f94');
  return (
    <Form layout="vertical" component="div">
      <div className={styles.workflowGrid}>
        <Form.Item label={t('workflow.strategy')}>
          <Select
            value={flow.strategy}
            onChange={selectStrategy}
            aria-label={t('workflow.strategy')}
            options={(Object.keys(counts) as Workflow['strategy'][]).map((value) => ({
              value,
              label: t(`workflow.strategyNames.${value}`),
            }))}
          />
        </Form.Item>
        <Form.Item label={t('workflow.review')}>
          <Select
            mode="multiple"
            value={flow.review}
            options={options}
            aria-label={t('workflow.review')}
            allowClear
            maxTagCount="responsive"
            placeholder={t('workflow.none')}
            onChange={(review) => onChange({ review })}
          />
        </Form.Item>
      </div>
      {flow.models.map((model, index) => (
        <div className={styles.fieldGroup} key={index}>
          <div className={styles.workflowGrid}>
            <Form.Item label={t('workflow.provider', { index: index + 1 })}>
              <Select
                aria-label={t('workflow.provider', { index: index + 1 })}
                value={model.provider}
                options={providers
                  .filter((p) => !(flow.strategy === 'top3' && index === 1 && p === 'f94'))
                  .map((value) => ({
                    value,
                    label:
                      value === 'f94'
                        ? t(platform ? 'workflow.ensemble' : 'workflow.lr')
                        : value === 'llm'
                          ? 'LLM'
                          : 'GLiNER',
                  }))}
                onChange={(provider) =>
                  changeModel(
                    index,
                    provider === 'f94' ? defaultModel : { provider, version: '', prompt: '' },
                  )
                }
              />
            </Form.Item>
            <Form.Item label={t('workflow.languages')}>
              <Checkbox.Group<'zh' | 'en'>
                options={[
                  { value: 'zh', label: '中文' },
                  { value: 'en', label: 'English' },
                ]}
                value={model.languages}
                onChange={(languages) => changeModel(index, { languages })}
              />
            </Form.Item>
          </div>
          <Form.Item label={t(model.provider === 'f94' ? 'workflow.hash' : 'workflow.version')}>
            <Input
              value={model.version}
              spellCheck={false}
              maxLength={128}
              aria-label={t('workflow.version')}
              onChange={(e) => changeModel(index, { version: e.target.value.trim() })}
            />
          </Form.Item>
          {model.provider !== 'f94' && (
            <Form.Item label={t('workflow.prompt')}>
              <Input.TextArea
                value={model.prompt}
                rows={3}
                maxLength={2000}
                onChange={(e) => changeModel(index, { prompt: e.target.value })}
              />
            </Form.Item>
          )}
        </div>
      ))}
      {platform && (
        <div className={styles.workflowGrid}>
          {(['fit_threshold', 'sample_rate'] as const).map((field) => (
            <Form.Item
              key={field}
              label={t(field === 'fit_threshold' ? 'workflow.fit' : 'workflow.sample')}
            >
              <InputNumber
                value={flow[field]}
                min={0}
                max={1}
                step={0.01}
                onChange={(v) => v !== null && onChange({ [field]: v })}
              />
            </Form.Item>
          ))}
        </div>
      )}
      <details className={styles.thresholds}>
        <summary>{t('workflow.thresholds')}</summary>
        <p className={styles.fieldGroupHint}>{t('workflow.thresholdHint')}</p>
        {options.map(({ value, label }) => (
          <div key={value}>
            <span>{label}</span>
            {showRaw && (
              <InputNumber
                value={flow.thresholds[value] ?? null}
                step={0.1}
                aria-label={label + ' LR'}
                placeholder="LR"
                onChange={(v) => threshold('thresholds', value, v)}
              />
            )}
            {showProbability && (
              <InputNumber
                value={(platform ? flow.thresholds : flow.probability_thresholds)?.[value] ?? null}
                step={0.01}
                min={0}
                max={1}
                aria-label={label + ' 0–1'}
                placeholder="0–1"
                onChange={(v) =>
                  threshold(platform ? 'thresholds' : 'probability_thresholds', value, v)
                }
              />
            )}
          </div>
        ))}
      </details>
    </Form>
  );
}
