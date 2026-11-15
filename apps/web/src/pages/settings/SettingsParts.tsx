import { Button, Skeleton, Tooltip } from 'antd';
import dayjs from 'dayjs';
import { CloudOff, GitBranch, ShieldCheck, Zap } from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

import { useConfigStatus } from '@/api/configs';
import { describeError } from '@/app/errorMessage';
import { ListEmpty } from '@/components/ListPanel';
import { Panel } from '@/components/Panel';

import styles from './SettingsPage.module.css';

const HASH_PREVIEW = 8;

export type ApplyMode = 'candidate' | 'now';

/** When a change takes effect: after activating the candidate configuration, or at once. */
export function ApplyTag({ mode }: { mode: ApplyMode }) {
  const { t } = useTranslation();
  const Icon = mode === 'candidate' ? GitBranch : Zap;
  return (
    <Tooltip title={t(`settings.apply.${mode}Hint`)}>
      <span className={styles.applyTag} data-mode={mode} tabIndex={0}>
        <Icon size={12} aria-hidden="true" />
        {t(`settings.apply.${mode}`)}
      </span>
    </Tooltip>
  );
}

/** What processing uses now and whether saved changes wait for activation. */
export function ConfigBanner() {
  const { t } = useTranslation();
  const status = useConfigStatus();

  if (!status.data) {
    return status.isPending ? (
      <div className={styles.banner}>
        <Skeleton active title={false} paragraph={{ rows: 1, width: '60%' }} />
      </div>
    ) : null;
  }

  const { active, candidate } = status.data;
  return (
    <div className={styles.banner} data-pending={candidate ? true : undefined} role="status">
      <span className={styles.bannerIcon} aria-hidden="true">
        {candidate ? <GitBranch size={18} /> : <ShieldCheck size={18} />}
      </span>
      <div className={styles.bannerText}>
        <strong>{t(candidate ? 'settings.config.pending' : 'settings.config.clean')}</strong>
        <p>{t(candidate ? 'settings.config.pendingHint' : 'settings.config.cleanHint')}</p>
      </div>
      <dl className={styles.hashes}>
        <Hash label={t('settings.config.active')} hash={active.content_hash} />
        {candidate && (
          <Hash
            label={t('settings.config.candidate')}
            hash={candidate.content_hash}
            extra={dayjs(candidate.created_at).format(t('settings.formats.savedAt'))}
          />
        )}
      </dl>
    </div>
  );
}

function Hash({ label, hash, extra }: { label: string; hash: string; extra?: ReactNode }) {
  return (
    <div className={styles.hash}>
      <dt>{label}</dt>
      <dd>
        <Tooltip title={hash}>
          <code>{hash.slice(0, HASH_PREVIEW)}</code>
        </Tooltip>
        {extra && <span className={styles.hashExtra}>{extra}</span>}
      </dd>
    </div>
  );
}

/** In place of a section until its settings load. */
export function SectionLoading({ cards = 2 }: { cards?: number }) {
  return (
    <>
      {Array.from({ length: cards }, (_, i) => (
        <Panel key={i} index={i} className={styles.card}>
          <Skeleton active paragraph={{ rows: 3 }} />
        </Panel>
      ))}
    </>
  );
}

export function SectionError({ error, onRetry, retrying }: SectionErrorProps) {
  const { t } = useTranslation();
  return (
    <Panel index={0} className={styles.card}>
      <ListEmpty
        icon={CloudOff}
        title={t('settings.error')}
        hint={describeError(error, t)}
        action={
          <Button type="primary" loading={retrying} onClick={onRetry}>
            {t('list.retry')}
          </Button>
        }
      />
    </Panel>
  );
}

interface SectionErrorProps {
  error: unknown;
  onRetry: () => void;
  retrying: boolean;
}

interface SectionHeadProps {
  id: string;
  title: string;
  hint?: ReactNode;
  mode?: ApplyMode;
  extra?: ReactNode;
}

/** The heading of a settings card, with when its changes take effect. */
export function SectionHead({ id, title, hint, mode, extra }: SectionHeadProps) {
  return (
    <header className={styles.sectionHead}>
      <div className={styles.sectionText}>
        <h2 id={id} className={styles.sectionTitle}>
          {title}
          {mode && <ApplyTag mode={mode} />}
        </h2>
        {hint && <p className={styles.sectionHint}>{hint}</p>}
      </div>
      {extra && <div className={styles.sectionActions}>{extra}</div>}
    </header>
  );
}
