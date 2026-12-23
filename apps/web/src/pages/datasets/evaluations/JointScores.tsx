import { Select, Spin } from 'antd';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';

import { useCoordination, useDeployment, useVersions } from '@/api/modelComparison';
import type { EvaluationDetail } from '@/api/modelEvaluations';
import { useFormat } from '@/i18n/format';

import { positiveId } from '../datasetState';
import { LoadError } from '../shared';
import { shortVersion } from '../trainingState';
import { type Drill, caseUrl } from './reportState';
import { ClassTable, Confusion } from './ScoreTables';
import styles from './Evaluations.module.css';
import ui from './Reports.module.css';

export function JointScores({ run }: { run: EvaluationDetail }) {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const { number, ratio } = useFormat();
  const platform = run.bundle.business_line === 'platform';
  const line = platform ? 'license' : 'platform';
  const deployment = useDeployment();
  const versions = useVersions(line);
  const options = [...(versions.data ?? [])].sort((a, b) => b.id - a.id);
  const selected = positiveId(params.get('partner'));
  const partner = options.find((v) => v.id === selected) ?? options[0];
  const pair = useCoordination(
    platform ? run.id : partner?.id,
    platform ? partner?.id : run.id,
    deployment.data?.active.id ?? 0,
  );
  if (deployment.error) return <LoadError error={deployment.error} retry={deployment.refetch} />;
  if (versions.error) return <LoadError error={versions.error} retry={versions.refetch} />;
  if (!versions.data || !deployment.data) return <Spin />;
  if (!partner)
    return <p className={ui.tip}>{t('comparison.needPair', { line: t(`datasets.${line}`) })}</p>;
  const result = pair.data;
  const report = result?.report;
  const drill: Drill = (filters) =>
    caseUrl(
      'platform',
      result!.platform_id,
      {
        license_id: result!.license_id,
        config_id: result!.config_id,
        manifest: result!.manifest,
        ...filters,
      },
      'joint',
      run.id,
    );
  return (
    <>
      <div className={styles.header}>
        <div className={styles.actions}>
          <strong>{t(`datasets.${line}`)}</strong>
          <Select<number>
            value={partner.id}
            aria-label={t('comparison.partner')}
            onChange={(id) => {
              const next = new URLSearchParams(params);
              next.set('partner', String(id));
              setParams(next, { replace: true, preventScrollReset: true });
            }}
            style={{ width: 365, maxWidth: '100%' }}
            labelRender={() => (
              <span title={partner.bundle.sha256}>
                {t('modelEval.task', { id: partner.id })} ·{' '}
                <span className={styles.fullVersion}>
                  #{partner.bundle.id} · {shortVersion(partner.bundle.sha256)} · {partner.eligible}
                </span>
                <span className={styles.compactVersion}>{partner.bundle.sha256.slice(0, 10)}…</span>
              </span>
            )}
            options={options.map((v) => ({
              value: v.id,
              label:
                t('modelEval.task', { id: v.id }) +
                ' · #' +
                v.bundle.id +
                ' · ' +
                shortVersion(v.bundle.sha256) +
                ' · ' +
                v.eligible,
              title: t('modelEval.dataset') + ' · ' + v.dataset_version,
            }))}
          />
        </div>
        <span className={styles.note}>
          {t('comparison.policy', { id: deployment.data.active.id })}
        </span>
      </div>
      <p className={styles.note}>{t('comparison.jointHint')}</p>
      {pair.error && <LoadError error={pair.error} retry={pair.refetch} />}
      {pair.isPending && <Spin />}
      {result && !pair.error && (
        <>
          <div className={styles.metadata}>
            <strong>
              {t('comparison.matched', {
                amount: report?.count ?? 0,
                total: platform ? run.eligible : partner.eligible,
              })}
            </strong>
            {Object.entries(result.exclusions).map(([key, value]) => (
              <span key={key}>
                {t(`comparison.skip.${key as keyof typeof result.exclusions}`)} {value}
              </span>
            ))}
          </div>
          {report ? (
            <>
              <dl className={styles.metrics}>
                {[
                  [t('comparison.accuracy'), ratio(report.correct / report.count)],
                  [t('comparison.changed'), number(report.changed)],
                  [t('comparison.improved'), number(report.improved)],
                  [t('comparison.regressed'), number(report.regressed)],
                ].map(([name, value]) => (
                  <div key={name}>
                    <dt>{name}</dt>
                    <dd>{value}</dd>
                  </div>
                ))}
              </dl>
              <div className={styles.header}>
                <h2>{t('comparison.final')}</h2>
                <div className={styles.actions}>
                  <Link to={drill({})}>
                    {t('comparison.allCases', { amount: number(report.count) })}
                  </Link>
                  <Link to={drill({ result: 'incorrect' })}>{t('comparison.errors')}</Link>
                </div>
              </div>
              <ClassTable line="platform" rows={report.per_class} drill={drill} />
              <Confusion line="platform" matrix={report.confusion} drill={drill} />
            </>
          ) : (
            <p className={ui.tip}>{t('comparison.unmatched')}</p>
          )}
        </>
      )}
    </>
  );
}
