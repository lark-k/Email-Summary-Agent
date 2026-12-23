import { Tooltip } from 'antd';
import dayjs from 'dayjs';
import { ArrowRight, ShieldCheck } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { ConfigRef, SnapshotChange } from '@/api/configs';
import { useConfigDiff } from '@/api/configs';
import { ListEmpty } from '@/components/ListPanel';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';
import settingsStyles from '@/pages/settings/SettingsPage.module.css';
import { SectionError, SectionHead, SectionLoading } from '@/pages/settings/SettingsParts';

import styles from './OptimizationPage.module.css';
import { groupByArea, isConfigArea, listDelta, valueText } from './optimizationState';

const HASH_PREVIEW = 8;

/** What activating the candidate configuration would change. */
export function ChangesSection() {
  const { t } = useTranslation();
  const format = useFormat();
  const diff = useConfigDiff();
  const areaName = (area: string) =>
    isConfigArea(area) ? t(`optimization.changes.areas.${area}`) : area;

  if (!diff.data) {
    return diff.error ? (
      <SectionError
        error={diff.error}
        onRetry={() => void diff.refetch()}
        retrying={diff.isFetching}
      />
    ) : (
      <SectionLoading cards={2} />
    );
  }

  const { base, target, changes } = diff.data;
  const versions = (
    <dl className={styles.versions}>
      <Version label={t('optimization.changes.active')} config={base} />
      {target.id !== base.id && (
        <>
          <ArrowRight size={14} aria-hidden="true" className={styles.arrow} />
          <Version label={t('optimization.changes.candidate')} config={target} />
        </>
      )}
    </dl>
  );

  if (target.id === base.id) {
    return (
      <Panel index={0} className={settingsStyles.card} aria-labelledby="optimization-changes">
        <SectionHead
          id="optimization-changes"
          title={t('optimization.changes.title')}
          hint={t('optimization.changes.hint')}
          extra={versions}
        />
        <ListEmpty
          icon={ShieldCheck}
          title={t('optimization.changes.none')}
          hint={t('optimization.changes.noneHint')}
        />
      </Panel>
    );
  }

  const stats = [
    { key: 'settings', value: changes.length },
    ...(['added', 'changed', 'removed'] as const).map((key) => ({
      key,
      value: changes.filter((change) => change.kind === key).length,
    })),
  ] as const;

  return (
    <>
      <Panel index={0} className={settingsStyles.card} aria-labelledby="optimization-changes">
        <SectionHead
          id="optimization-changes"
          title={t('optimization.changes.title')}
          hint={t('optimization.changes.hint')}
          extra={versions}
        />
        <ul className={styles.stats}>
          {stats.map(({ key, value }) => (
            <li key={key} data-stat={key}>
              <strong>{format.number(value)}</strong>
              <span>{t(`optimization.changes.stats.${key}`)}</span>
            </li>
          ))}
        </ul>
      </Panel>

      <Panel index={1} className={settingsStyles.card} aria-labelledby="optimization-settings">
        <SectionHead
          id="optimization-settings"
          title={t('optimization.changes.settings')}
          hint={t('optimization.changes.settingsHint')}
        />
        {changes.length === 0 ? (
          <p className={styles.quiet}>{t('optimization.changes.noSettings')}</p>
        ) : (
          <div className={styles.areas}>
            {groupByArea(changes).map(({ area, changes: list }) => (
              <section key={area} className={styles.area} aria-label={areaName(area)}>
                <h3 className={styles.areaTitle}>{areaName(area)}</h3>
                <ul className={styles.changeList}>
                  {list.map((change) => (
                    <li key={change.path.join('\u0000')}>
                      <ChangeRow change={change} />
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </div>
        )}
      </Panel>
    </>
  );
}

function Version({ label, config }: { label: string; config: ConfigRef }) {
  const { t } = useTranslation();
  return (
    <div className={styles.version}>
      <dt>{label}</dt>
      <dd>
        <Tooltip title={config.content_hash}>
          <code>{config.content_hash.slice(0, HASH_PREVIEW)}</code>
        </Tooltip>
        <span className={settingsStyles.hashExtra}>
          {dayjs(config.created_at).format(t('settings.formats.savedAt'))}
        </span>
      </dd>
    </div>
  );
}

function ChangeRow({ change }: { change: SnapshotChange }) {
  const { t } = useTranslation();
  const rest = change.path.slice(1);
  const delta = change.kind === 'changed' ? listDelta(change.before, change.after) : null;
  return (
    <article className={styles.changeRow} data-kind={change.kind}>
      <div className={styles.changeHead}>
        <code className={styles.path}>{rest.length > 0 ? rest.join(' › ') : change.path[0]}</code>
        <span className={styles.kind} data-kind={change.kind}>
          {t(`optimization.changes.kinds.${change.kind}`)}
        </span>
      </div>
      {delta ? (
        <ul className={styles.delta} aria-label={t('optimization.changes.kinds.changed')}>
          {(['added', 'removed'] as const).flatMap((side) =>
            delta[side].map((value) => (
              <li key={`${side}:${String(value)}`} data-delta={side}>
                <span className={styles.visuallyHidden}>
                  {t(`optimization.changes.kinds.${side}`)}:{' '}
                </span>
                {String(value)}
              </li>
            )),
          )}
        </ul>
      ) : (
        <div className={styles.values}>
          {change.kind !== 'added' && <Value value={change.before} tone="before" />}
          {change.kind === 'changed' && (
            <ArrowRight size={13} aria-hidden="true" className={styles.arrow} />
          )}
          {change.kind !== 'removed' && <Value value={change.after} tone="after" />}
        </div>
      )}
    </article>
  );
}

function Value({ value, tone }: { value: unknown; tone: 'before' | 'after' }) {
  const { t } = useTranslation();
  const text = value === null || value === undefined ? null : valueText(value);
  return (
    <pre className={styles.value} data-tone={tone}>
      <span className={styles.visuallyHidden}>
        {t(tone === 'before' ? 'annotations.before' : 'annotations.after')}
      </span>
      {text ?? t('optimization.changes.noValue')}
    </pre>
  );
}
