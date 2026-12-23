import { Alert, Button, Empty, Pagination, Select, Spin, Tag } from 'antd';
import { ArrowLeft, ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useSearchParams } from 'react-router';

import type { BusinessLine } from '@/api/annotations';
import { ASSESSMENTS, useDatasetSummary } from '@/api/datasets';
import { type CaseFilter, type ScoredThread, useScoredThreads } from '@/api/modelComparison';
import { useModelDetail } from '@/api/modelEvaluations';
import { PageHeader } from '@/components/PageHeader';
import { Panel } from '@/components/Panel';
import { useFormat } from '@/i18n/format';

import { evaluationUrl, positiveId, readFilters, useDisplay } from '../datasetState';
import { DetailDrawer } from '../DatasetThreads';
import { LoadError } from '../shared';
import { shortVersion } from '../trainingState';
import { caseUrl, reportUrl, views } from './reportState';
import styles from './Evaluations.module.css';
import ui from './Reports.module.css';

function Distribution({ line, values }: { line: BusinessLine; values: ScoredThread['scores'] }) {
  const { t } = useTranslation();
  const { data } = useDatasetSummary(line);
  const { category, percent } = useDisplay(line, data?.categories);
  const { score } = useFormat();
  if (!values) return <p className={styles.note}>{t('comparison.noFirstScores')}</p>;
  return (
    <div className={ui.scoreList}>
      <strong>
        {t(line === 'platform' ? 'comparison.probabilities' : 'comparison.decisions')}
      </strong>
      <dl>
        {Object.entries(values)
          .sort((a, b) => b[1] - a[1])
          .map(([code, value]) => (
            <div key={code}>
              <dt>{category(code)}</dt>
              <dd title={String(value)}>{line === 'platform' ? percent(value) : score(value)}</dd>
            </div>
          ))}
      </dl>
    </div>
  );
}

function Outcome({ row }: { row: ScoredThread }) {
  const { t } = useTranslation();
  return (
    <Tag color={row.correct ? 'success' : 'error'}>
      {t(row.correct ? 'datasets.result.correct' : 'datasets.result.incorrect')}
    </Tag>
  );
}

function Evidence({
  item,
  line,
  category,
}: {
  item: ScoredThread;
  line: BusinessLine;
  category: (code: string) => string;
}) {
  const { t } = useTranslation();
  const license = useDisplay('license');
  return (
    <div className={ui.evidence}>
      <div className={styles.header}>
        <strong>{t('comparison.frozen')}</strong>
        <Outcome row={item} />
      </div>
      <div className={styles.metadata}>
        <span>{t('datasets.expected', { category: category(item.expected) })}</span>
        {item.before && <span>{t('comparison.before', { code: category(item.before) })}</span>}
        {item.license_code && <span>License · {license.category(item.license_code)}</span>}
        <span>{t('datasets.predicted', { category: category(item.predicted) })}</span>
        {item.predicted !== item.raw && (
          <span>{t('comparison.original', { code: category(item.raw) })}</span>
        )}
      </div>
      <Distribution line={line} values={item.scores} />
      {item.license_scores && <Distribution line="license" values={item.license_scores} />}
      <p className={styles.note}>{t('comparison.currentConversation')}</p>
    </div>
  );
}

export function ScoredThreads({ id }: { id: number }) {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const { business_line: line } = readFilters(params);
  const summary = useDatasetSummary(line);
  const { category, format, percent } = useDisplay(line, summary.data?.categories);
  const license = useDisplay('license');
  const { score } = useFormat();
  const job = useModelDetail(id);
  const run = job.data;
  const valid = !!run && run.bundle.business_line === line && run.status === 'completed';
  const mode = params.get('mode');
  const tab = views.find((v) => v === params.get('tab')) ?? 'classes';
  const origin = positiveId(params.get('origin'));
  const filters: CaseFilter = {
    stage: params.get('stage') === 'first' ? 'first' : 'latest',
    mode: mode === 'full' || mode === 'automatic' ? mode : 'raw',
    expected: params.get('expected') || undefined,
    predicted: params.get('predicted') || undefined,
    result: ASSESSMENTS.find((key) => key === params.get('result')),
    page: positiveId(params.get('page')) ?? 1,
    license_id: positiveId(params.get('license_id')),
    config_id: positiveId(params.get('config_id')),
    manifest: params.get('manifest') || undefined,
  };
  const pair = filters.license_id;
  const secondary = useModelDetail(pair);
  const rows = useScoredThreads(id, filters, valid && !job.error);
  const data = rows.error ? undefined : rows.data;
  const back =
    pair && origin === pair
      ? reportUrl('license', pair, 'joint', 'latest', { partner: id })
      : reportUrl(line, tab === 'comparison' && origin ? origin : id, tab, filters.stage, {
          partner: pair,
          mode: !pair && line === 'platform' ? filters.mode : undefined,
        });
  const go = (change: CaseFilter) =>
    void navigate(caseUrl(line, id, { ...filters, page: 1, ...change }, tab, origin));
  const thread = positiveId(params.get('thread'));
  const selected = data?.items.find((item) => item.thread_id === thread && item.readable);
  const threadUrl = (threadId?: number) => {
    const next = new URLSearchParams(params);
    if (threadId) next.set('thread', String(threadId));
    else next.delete('thread');
    setParams(next, { replace: true, preventScrollReset: true });
  };
  const categories = (summary.data?.categories ?? []).map((row) => ({
    value: row.category,
    label: category(row.category),
  }));
  const outcomes = line === 'platform' ? ASSESSMENTS.slice(0, 2) : ASSESSMENTS;
  return (
    <>
      <PageHeader
        title={t('comparison.caseTitle')}
        description={t('comparison.caseNote')}
        extra={
          <Button icon={<ArrowLeft size={15} />} onClick={() => navigate(back)}>
            {t('comparison.back')}
          </Button>
        }
      />
      {job.error ? (
        <LoadError error={job.error} retry={job.refetch} />
      ) : job.isPending ? (
        <Spin />
      ) : !valid ? (
        <Alert
          type="warning"
          showIcon
          title={t(
            run?.status === 'completed'
              ? 'errors.details.evaluation_bundle_mismatch'
              : 'errors.details.evaluation_incomplete',
          )}
          action={<Link to={evaluationUrl(line)}>{t('modelEval.latestRun')}</Link>}
        />
      ) : (
        <Panel index={0} className={styles.panel}>
          <div className={styles.header}>
            <div className={styles.actions}>
              <h2>{t(pair ? 'comparison.final' : `datasets.${line}`)}</h2>
              <Tag color="blue">{t('modelEval.task', { id })}</Tag>
              {pair && <Tag color="cyan">License · {t('modelEval.task', { id: pair })}</Tag>}
              {line === 'platform' && !pair && (
                <Tag>
                  {t(filters.stage === 'first' ? 'modelEval.first' : 'modelEval.latest')} ·{' '}
                  {t(
                    filters.mode === 'automatic'
                      ? 'modelEval.automatic'
                      : filters.mode === 'full'
                        ? 'comparison.full'
                        : 'comparison.raw',
                  )}
                </Tag>
              )}
            </div>
            {data && <strong>{t('comparison.allCases', { amount: format(data.total) })}</strong>}
          </div>
          <div className={styles.metadata}>
            <span title={run.bundle.sha256}>
              {t('training.modelVersion')} #{run.bundle.id} · {shortVersion(run.bundle.sha256)}
            </span>
            <span title={run.dataset_version}>
              {t('modelEval.dataset')} · {shortVersion(run.dataset_version)}
            </span>
            {pair && secondary.data && (
              <span title={secondary.data.bundle.sha256}>
                License #{secondary.data.bundle.id} · {shortVersion(secondary.data.bundle.sha256)}
              </span>
            )}
            {filters.config_id && <span>{t('comparison.policy', { id: filters.config_id })}</span>}
          </div>
          <div className={ui.filters}>
            {(['expected', 'predicted'] as const).map((key) => (
              <Select<string>
                key={key}
                allowClear
                aria-label={t(`comparison.${key}`)}
                placeholder={t(`comparison.${key}`)}
                value={filters[key]}
                options={categories}
                onChange={(code) => go({ [key]: code })}
              />
            ))}
            <Select
              allowClear
              aria-label={t('comparison.outcome')}
              placeholder={t('comparison.outcome')}
              value={filters.result}
              options={outcomes.map((value) => ({ value, label: t(`datasets.result.${value}`) }))}
              onChange={(result) => go({ result })}
            />
            <Button
              onClick={() => go({ expected: undefined, predicted: undefined, result: undefined })}
            >
              {t('comparison.reset')}
            </Button>
          </div>
          {rows.error && <LoadError error={rows.error} retry={rows.refetch} />}
          {rows.isPending && <Spin />}
          {data &&
            (data.items.length ? (
              <div className={ui.threads}>
                <div aria-hidden className={ui.columns}>
                  <span>{t('comparison.conversation')}</span>
                  <span>{t('comparison.expected')}</span>
                  <span>{t('comparison.predicted')}</span>
                  <span>{t(pair ? 'comparison.inputs' : 'comparison.score')}</span>
                  <span>{t('comparison.outcome')}</span>
                </div>
                {data.items.map((item) => {
                  const value = item.scores?.[item.raw];
                  const name = '#' + item.thread_id + (item.subject ? ' · ' + item.subject : '');
                  return (
                    <button
                      type="button"
                      key={item.thread_id}
                      className={ui.row}
                      disabled={!item.readable}
                      onClick={() => threadUrl(item.thread_id)}
                    >
                      <span className={ui.subject} title={name}>
                        {name}
                        {!item.readable && ' · ' + t('comparison.unavailable')}
                      </span>
                      <span data-title={t('comparison.expected')}>{category(item.expected)}</span>
                      <span data-title={t('comparison.predicted')}>
                        {category(item.predicted)}
                        {item.predicted !== item.raw && !pair && (
                          <small>{t('comparison.original', { code: category(item.raw) })}</small>
                        )}
                      </span>
                      <span data-title={t(pair ? 'comparison.inputs' : 'comparison.score')}>
                        {item.before && item.license_code ? (
                          <>
                            {category(item.before)} / {license.category(item.license_code)}
                          </>
                        ) : value === undefined ? (
                          '–'
                        ) : line === 'platform' ? (
                          percent(value)
                        ) : (
                          score(value)
                        )}
                      </span>
                      <span>
                        <Outcome row={item} />
                        {item.readable && <ChevronRight size={16} aria-hidden />}
                      </span>
                    </button>
                  );
                })}
              </div>
            ) : (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('comparison.empty')} />
            ))}
          {data && (
            <Pagination
              current={filters.page}
              total={data.total}
              pageSize={data.page_size}
              size="small"
              hideOnSinglePage
              showSizeChanger={false}
              onChange={(page) => go({ page })}
            />
          )}
          <DetailDrawer
            line={line}
            threadId={selected?.thread_id}
            category={category}
            onClose={() => threadUrl()}
            context={selected && <Evidence line={line} item={selected} category={category} />}
          />
        </Panel>
      )}
    </>
  );
}
