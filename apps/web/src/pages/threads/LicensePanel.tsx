import { Button, Popconfirm, Select, Tooltip } from 'antd';

import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useIsAdmin } from '@/api/session';
import type { LicenseInfo, LicenseIntent } from '@/api/threads';
import { LICENSE_INTENTS, useLicenseReview } from '@/api/threads';
import { Panel, PanelHeader } from '@/components/Panel';
import en from '@/locales/en.json';

import styles from './ThreadDetailPage.module.css';

type Reason = keyof typeof en.routing.reasons;
export function DecisionReasons({ reasons }: { reasons: string[] }) {
  const { t } = useTranslation();
  if (!reasons.length) return null;
  return (
    <div className={styles.review}>
      {reasons.map((reason) => (
        <div key={reason}>
          {Object.hasOwn(en.routing.reasons, reason)
            ? t(`routing.reasons.${reason as Reason}`)
            : reason}
        </div>
      ))}
    </div>
  );
}

export function LicensePanel({ threadId, info }: { threadId: number; info: LicenseInfo }) {
  const { t } = useTranslation();
  const admin = useIsAdmin();
  const review = useLicenseReview(threadId, info.message_id);
  const [choice, setChoice] = useState<LicenseIntent | undefined>();
  const isLocal = info.provider === 'f94';
  return (
    <Panel index={1} className={styles.licensePanel} aria-labelledby="license-title">
      <PanelHeader
        id="license-title"
        title={t('routing.title')}
        subtitle={info.reviewed ? t('routing.reviewed') : t('routing.independent')}
      />
      {info.scores && (
        <dl className={styles.licenseScores}>
          {LICENSE_INTENTS.map((code) => (
            <div key={code} data-selected={code === info.intent || undefined}>
              <dt>{t(`routing.intent.${code}`)}</dt>
              <dd title={String(info.scores?.[code])}>{info.scores?.[code]?.toFixed(4) ?? '–'}</dd>
            </div>
          ))}
        </dl>
      )}
      <p className={styles.licenseMeta}>
        {info.model && (
          <Tooltip title={info.model}>
            <span>
              {isLocal ? t('workflow.lr') : `${info.provider} · ${info.model.slice(0, 12)}`}
            </span>
          </Tooltip>
        )}
        {info.scores && <span>{t(isLocal ? 'routing.logits' : 'routing.probabilities')}</span>}
        {info.task_id && <strong>{t('routing.task', { id: info.task_id })}</strong>}
      </p>
      <DecisionReasons reasons={info.reasons} />
      {info.status === 'review' && admin && (
        <div className={styles.licenseActions}>
          <Select
            value={choice}
            onChange={setChoice}
            aria-label={t('routing.resolve')}
            placeholder={t('routing.resolve')}
            options={LICENSE_INTENTS.map((code) => ({
              value: code,
              label: code === 'unclassified' ? t('routing.reject') : t(`routing.intent.${code}`),
            }))}
          />
          <Popconfirm
            title={t(choice === 'unclassified' ? 'routing.confirmReject' : 'routing.confirmQueue')}
            disabled={!choice}
            onConfirm={() => choice && review.mutate(choice)}
          >
            <Button type="primary" disabled={!choice} loading={review.isPending}>
              {t('routing.review')}
            </Button>
          </Popconfirm>
        </div>
      )}
    </Panel>
  );
}
