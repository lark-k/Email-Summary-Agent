import { Button, Popconfirm, Select, Tooltip } from 'antd';
import { ExternalLink } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useIsAdmin } from '@/api/session';
import type { LicenseInfo, LicenseIntent } from '@/api/threads';
import { LICENSE_INTENTS, useLicenseReview } from '@/api/threads';
import { Panel, PanelHeader } from '@/components/Panel';
import en from '@/locales/en.json';

import styles from './ThreadDetailPage.module.css';

type Reason = keyof typeof en.routing.reasons;

function agentDetailsUrl(base: string, ticket: string) {
  const url = new URL(base, window.location.origin);
  // Preserve the host when moving between the local consoles. Browser sessions are host-specific.
  if (url.hostname === '127.0.0.1' && window.location.hostname === 'localhost') {
    url.hostname = 'localhost';
  }
  url.hash = encodeURIComponent(ticket);
  return url.href;
}

export function DecisionReasons({
  reasons,
  coordinated = false,
}: {
  reasons: string[];
  coordinated?: boolean;
}) {
  const { t } = useTranslation();
  if (!reasons.length) return null;
  return (
    <div className={styles.review}>
      {reasons.map((reason) => {
        const key = coordinated && reason === 'insufficient_evidence' ? 'category_review' : reason;
        return (
          <div key={reason}>
            {Object.hasOwn(en.routing.reasons, key)
              ? t(`routing.reasons.${key as Reason}`)
              : reason}
          </div>
        );
      })}
    </div>
  );
}

export function LicensePanel({ threadId, info }: { threadId: number; info: LicenseInfo }) {
  const { t } = useTranslation();
  const admin = useIsAdmin();
  const review = useLicenseReview(threadId, info.message_id);
  const [choice, setChoice] = useState<LicenseIntent | undefined>();
  const isLocal = info.provider === 'f94';
  const agentConsole = import.meta.env.VITE_LICENSE_AGENT_CONSOLE_URL;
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
        {info.task_id && !info.agent && <strong>{t('routing.task', { id: info.task_id })}</strong>}
        {info.retrying && <span>{t('routing.retrying')}</span>}
      </p>
      {info.agent && (
        <div className={styles.agentReceipt}>
          <strong>{info.agent.ticket}</strong>
          <span>{t(`routing.agent.${info.agent.state}`)}</span>
          {agentConsole && (
            <a
              href={agentDetailsUrl(agentConsole, info.agent.ticket)}
              target="_blank"
              rel="noopener noreferrer"
            >
              {t('routing.details')} <ExternalLink size={14} aria-hidden />
            </a>
          )}
        </div>
      )}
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
