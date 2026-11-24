import { ArrowUpRight, BellOff, Megaphone } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { Overview } from '@/api/overview';
import { useIsAdmin } from '@/api/session';
import { AnimatedNumber } from '@/components/AnimatedNumber';
import { Panel, PanelHeader } from '@/components/Panel';
import { useFormat } from '@/i18n/format';
import { excludedLink } from '@/pages/excluded/excludedState';

import styles from './ExcludedCard.module.css';

export function ExcludedCard({ data, index }: { data: Overview; index: number }) {
  const { t } = useTranslation();
  const format = useFormat();
  const admin = useIsAdmin();
  const { marketing, system_notifications: system } = data.excluded;
  const total = marketing + system;
  const fortnight = data.trend.reduce((sum, p) => sum + p.excluded, 0);
  const rows = [
    { key: 'marketing', icon: Megaphone, count: marketing },
    { key: 'system', icon: BellOff, count: system },
  ] as const;

  return (
    <Panel index={index} className={styles.card} aria-labelledby="overview-excluded">
      <PanelHeader
        id="overview-excluded"
        title={t('overview.excluded.title')}
        subtitle={t('overview.excluded.subtitle')}
        extra={
          admin ? (
            <Link
              to={excludedLink('marketing', data.date, data.date, data.group?.id)}
              className={styles.link}
            >
              {t('overview.excluded.view')}
              <ArrowUpRight size={14} aria-hidden="true" />
            </Link>
          ) : null
        }
      />
      <div className={styles.total}>
        <AnimatedNumber value={total} className={styles.value} />
        <span className={styles.fortnight}>
          {t('overview.excluded.fortnight', { count: format.number(fortnight) })}
        </span>
      </div>

      <ul className={styles.rows}>
        {rows.map(({ key, icon: Icon, count }) => (
          <li key={key} className={styles.row} data-kind={key}>
            <span className={styles.rowIcon} aria-hidden="true">
              <Icon size={15} />
            </span>
            <span className={styles.rowBody}>
              <span className={styles.rowHead}>
                <span>{t(`overview.excluded.${key}`)}</span>
                <span className="tabular">{format.number(count)}</span>
              </span>
              <span className={styles.track} aria-hidden="true">
                <span style={{ width: total > 0 ? `${(count / total) * 100}%` : '0%' }} />
              </span>
            </span>
          </li>
        ))}
      </ul>
      <p className={styles.note}>{t('overview.excluded.note')}</p>
    </Panel>
  );
}
