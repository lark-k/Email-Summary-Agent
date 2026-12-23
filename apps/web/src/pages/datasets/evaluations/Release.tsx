import { App, Button, Drawer } from 'antd';
import { ArrowRight, GitPullRequest, History, RotateCcw, ShieldCheck } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { BusinessLine } from '@/api/annotations';
import { useRollbackConfig } from '@/api/configs';
import {
  type Deployment,
  type DeploymentVersion,
  useDeployment,
  useProposeModel,
} from '@/api/modelComparison';
import type { EvaluationDetail } from '@/api/modelEvaluations';
import { ModelGate } from '@/pages/optimization/EvaluationSection';

import { shortVersion } from '../trainingState';
import styles from './Evaluations.module.css';
import ui from './Reports.module.css';

function Change({
  active,
  target,
  line,
}: {
  active: DeploymentVersion;
  target: DeploymentVersion;
  line: BusinessLine;
}) {
  const { t } = useTranslation();
  return (
    <>
      <div className={ui.change}>
        {[active, target].map((config, i) => (
          <div key={config.id}>
            {i === 1 && <ArrowRight size={16} aria-hidden />}
            <span>
              {t(i === 0 ? 'comparison.live' : 'comparison.target')} · #{config.id}
            </span>
            <strong>{t(`workflow.strategyNames.${config.workflows[line].strategy}`)}</strong>
            {config.workflows[line].models.map((m, j) => (
              <code key={j} title={m.version}>
                {shortVersion(m.version)}
              </code>
            ))}
          </div>
        ))}
      </div>
      <p className={styles.note}>
        {t('comparison.oneLine', {
          line: t(`workflow.${line}`),
          other: t(line === 'platform' ? 'workflow.license' : 'workflow.platform'),
        })}
      </p>
    </>
  );
}

function Review({ data, open, onClose }: { data: Deployment; open: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  if (!data.candidate || !data.candidate_line) return null;
  return (
    <Drawer
      title={t('comparison.release') + ' · ' + t(`workflow.${data.candidate_line}`)}
      size={920}
      open={open}
      onClose={onClose}
      destroyOnHidden
    >
      <div className={ui.drawer}>
        <Change active={data.active} target={data.candidate} line={data.candidate_line} />
        <p className={styles.note}>{t('comparison.gateNote')}</p>
        <ModelGate active={data.active.id} candidate={data.candidate.id} />
      </div>
    </Drawer>
  );
}

export function ReleaseActions({ data }: { data: Deployment }) {
  const { t } = useTranslation();
  const { modal, message } = App.useApp();
  const [review, setReview] = useState<number>();
  const rollback = useRollbackConfig();
  const { active, candidate, candidate_line: line, previous, previous_line: last } = data;
  const restore = () => {
    if (!previous || !last || candidate) return;
    modal.confirm({
      title: t('comparison.rollbackTitle', { id: previous.id }),
      width: 540,
      content: (
        <div className={ui.stack}>
          <Change active={active} target={previous} line={last} />
          <code className={ui.hash}>{previous.content_hash}</code>
        </div>
      ),
      okText: t('comparison.rollback'),
      okButtonProps: { danger: true },
      cancelText: t('list.cancel'),
      onOk: async () => {
        const result = await rollback.mutateAsync({
          active_id: active.id,
          effective_config_id: previous.id,
        });
        if (result.active.content_hash === previous.content_hash)
          void message.success(t('comparison.restored', { id: previous.id }));
        else void message.warning(t('errors.details.deployment_changed'));
      },
    });
  };
  return (
    <div className={styles.actions}>
      {candidate && line && (
        <Button
          onClick={() => setReview(candidate.id)}
          type="primary"
          icon={<ShieldCheck size={15} />}
        >
          {t('comparison.reviewCandidate', { id: candidate.id })}
        </Button>
      )}
      {candidate && !line && (
        <Link to="/optimization?section=evaluation">{t('comparison.pendingElsewhere')}</Link>
      )}
      {last && previous && !candidate && (
        <Button onClick={restore} loading={rollback.isPending} icon={<RotateCcw size={15} />}>
          {t('comparison.rollbackLine', { line: t(`datasets.${last}`) })}
        </Button>
      )}
      {!candidate && (
        <Link to="/optimization?section=evaluation" className={ui.historyLink}>
          <History size={15} />
          {t('comparison.configHistory')}
        </Link>
      )}
      <Review
        data={data}
        open={!!candidate && review === candidate.id}
        onClose={() => setReview(undefined)}
      />
    </div>
  );
}

export function Propose({ run }: { run: EvaluationDetail }) {
  const { t } = useTranslation();
  const { modal } = App.useApp();
  const { data, error } = useDeployment();
  const propose = useProposeModel();
  const [review, setReview] = useState<number>();
  if (error || !data || !run.report || run.status !== 'completed') return null;
  const line = run.bundle.business_line;
  const active = data.active.workflows[line];
  const same =
    active.strategy === 'single' &&
    active.models.some((m) => m.provider === 'f94' && m.version === run.bundle.sha256);
  const pending =
    data.candidate_line === line &&
    data.candidate?.workflows[line].models[0]?.version === run.bundle.sha256;
  if (same)
    return (
      <span className={styles.verified}>
        <ShieldCheck size={14} />
        {t('comparison.live')}
      </span>
    );
  if (data.candidate && !pending)
    return <span className={styles.note}>{t('comparison.pending')}</span>;
  const create = () =>
    modal.confirm({
      title: t('comparison.proposeTitle', { id: run.bundle.id }),
      content: (
        <div className={ui.stack}>
          <span>
            {t(`workflow.${line}`)} · {t('modelEval.task', { id: run.id })}
          </span>
          <code className={ui.hash}>{run.bundle.sha256}</code>
          <span>{t('comparison.proposeBody', { line: t(`datasets.${line}`) })}</span>
        </div>
      ),
      okText: t('comparison.propose'),
      cancelText: t('list.cancel'),
      onOk: async () => {
        const candidate = await propose.mutateAsync({
          active_id: data.active.id,
          business_line: line,
          evaluation_id: run.id,
        });
        setReview(candidate.id);
      },
    });
  return (
    <>
      <Button
        icon={<GitPullRequest size={15} />}
        loading={propose.isPending}
        onClick={() => (pending ? setReview(data.candidate?.id) : create())}
      >
        {t(pending ? 'comparison.release' : 'comparison.propose')}
      </Button>
      <Review
        data={data}
        open={!!pending && review === data.candidate?.id}
        onClose={() => setReview(undefined)}
      />
    </>
  );
}
