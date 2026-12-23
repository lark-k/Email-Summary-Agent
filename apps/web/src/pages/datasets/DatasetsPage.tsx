import { Button, Empty, Input, Pagination, Select, Spin, Tag } from 'antd';
import {
  Download,
  FlaskConical,
  GitCompareArrows,
  RotateCcw,
  SlidersHorizontal,
} from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, Navigate, useLocation, useNavigate, useSearchParams } from 'react-router';

import {
  type Counts,
  type Filters,
  type Review,
  useDatasetSummary,
  useDatasetThreads,
} from '@/api/datasets';
import { useIsAdmin } from '@/api/session';
import { PageHeader } from '@/components/PageHeader';
import { Panel } from '@/components/Panel';

import { DatasetStatsButton } from './index';
import {
  datasetUrl,
  evaluationUrl,
  partitions,
  positiveId,
  readFilters,
  totals,
  listFilters,
  useDisplay,
} from './datasetState';
import { DatasetTable, DetailDrawer } from './DatasetThreads';
import { ModelEvaluations } from './evaluations/ModelEvaluations';
import { ScoredThreads } from './evaluations/ScoredThreads';
import { TrainingPage } from './TrainingPage';
import { trainingUrl } from './trainingState';
import { LineSwitch, LoadError, SplitBar } from './shared';
import styles from './Datasets.module.css';

function PartitionLinks({ filters, counts }: { filters: Filters; counts?: Counts }) {
  const { t } = useTranslation();
  const { business_line, dataset } = filters;
  const { format } = useDisplay(business_line);
  return (
    <nav className={styles.partitions} aria-label={t('datasets.set')}>
      {partitions(business_line).map((key) => {
        const active = key === dataset;
        const target = { business_line, dataset: key, category: filters.category };
        const usable =
          counts && (key === 'train' || key === 'eval')
            ? t('datasets.usableCount', { amount: format(counts[`${key}_with_text`]) })
            : undefined;
        return (
          <div key={key} data-active={active}>
            <Link to={datasetUrl(target)} aria-current={active ? 'page' : undefined}>
              <span>{t(`datasets.part.${key}`)}</span>{' '}
              <strong>{counts ? format(counts[key]) : '–'}</strong>
            </Link>
            {usable && (
              <Link
                className={styles.usable}
                data-selected={active && filters.usable}
                to={datasetUrl({ ...target, usable: true })}
                aria-label={`${t(`datasets.part.${key}`)} · ${usable}`}
              >
                {usable}
              </Link>
            )}
          </div>
        );
      })}
    </nav>
  );
}

function ReportFilters({
  filters,
  category,
}: {
  filters: Filters;
  category: (code: string) => string;
}) {
  const { t } = useTranslation();
  const { run_id, result, expected, predicted } = filters;
  if (!run_id) return null;
  return (
    <div className={styles.report}>
      <Tag color="blue">{t('datasets.run', { id: run_id })}</Tag>
      {result && <Tag>{t(`datasets.result.${result}`)}</Tag>}
      {expected && <Tag>{t('datasets.expected', { category: category(expected) })}</Tag>}
      {predicted && <Tag>{t('datasets.predicted', { category: category(predicted) })}</Tag>}
      <Link to={datasetUrl(listFilters(filters))}>{t('datasets.clearRun')}</Link>
    </div>
  );
}

export default function DatasetsPage() {
  const admin = useIsAdmin();
  const [params] = useSearchParams();
  const view = params.get('view');
  const evaluationId = positiveId(params.get('job_id'));
  if (admin && view === 'scores' && evaluationId) return <ScoredThreads id={evaluationId} />;
  if (admin && view === 'evaluations') return <ModelEvaluations />;
  if (admin && (view === 'exports' || view === 'disagreements')) {
    return <TrainingPage view={view} />;
  }
  return <ConversationList />;
}

function ConversationList() {
  const { t } = useTranslation();
  const admin = useIsAdmin();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const filters = readFilters(params);
  const { business_line: line, dataset, page = 1 } = filters;
  const threadId = positiveId(params.get('thread'));
  const summary = useDatasetSummary(line);
  const threads = useDatasetThreads(filters);
  const data = threads.error ? undefined : threads.data;
  const categories = summary.error ? undefined : summary.data?.categories;
  const counts =
    categories &&
    totals(
      filters.category ? categories.filter((row) => row.category === filters.category) : categories,
    );
  const [expanded, setExpanded] = useState(false);
  const activeSelect = !!(
    filters.category ||
    filters.review_status ||
    filters.usable !== undefined
  );
  const { category, format, percent } = useDisplay(line, categories);
  const hasFilters = !!(filters.q || activeSelect || filters.run_id);
  const update = (changes: Partial<Filters>) =>
    navigate(datasetUrl({ ...filters, page: undefined, ...changes }));
  const clear = () => navigate(datasetUrl({ business_line: line, dataset }));
  const close = () => {
    if (location.state?.fromDatasetList) void navigate(-1);
    else void navigate(datasetUrl(filters), { replace: true });
  };
  if (data && !threadId && page > 1 && !data.items.length) {
    return (
      <Navigate
        replace
        to={datasetUrl({ ...filters, page: Math.max(1, Math.ceil(data.total / data.page_size)) })}
      />
    );
  }
  return (
    <>
      <PageHeader
        title={t('nav.datasets')}
        description={t(admin ? 'datasets.description' : 'datasets.assigned')}
        extra={
          <>
            {admin && (
              <>
                <Button
                  icon={<GitCompareArrows size={16} />}
                  onClick={() =>
                    navigate(trainingUrl({ business_line: line, view: 'disagreements' }))
                  }
                >
                  {t('training.disagreements')}
                </Button>
                <Button
                  icon={<Download size={16} />}
                  onClick={() => navigate(trainingUrl({ business_line: line, view: 'exports' }))}
                >
                  {t('training.exports')}
                </Button>
                <Button
                  icon={<FlaskConical size={16} />}
                  onClick={() => navigate(evaluationUrl(line))}
                >
                  {t('modelEval.title')}
                </Button>
              </>
            )}
            <DatasetStatsButton line={line} />
          </>
        }
      />
      <Panel index={0} className={styles.panel} data-fill-viewport>
        <div className={styles.toolbar}>
          <LineSwitch
            line={line}
            onChange={(business_line) =>
              navigate(
                datasetUrl({
                  business_line,
                  dataset: dataset === 'isolated' ? 'train' : dataset,
                }),
                { flushSync: true },
              )
            }
          />
          {counts && counts.train + counts.eval > 0 && (
            <div className={styles.proportion} title={t('datasets.denominator')}>
              {hasFilters && (
                <span className={styles.scope}>
                  {filters.category ? category(filters.category) : t('datasets.allCategories')}
                </span>
              )}
              <Link
                to={datasetUrl({
                  business_line: line,
                  dataset: 'train',
                  category: filters.category,
                })}
              >
                {t('datasets.part.train')} {percent(counts.train / (counts.train + counts.eval))}
              </Link>
              <SplitBar counts={counts} />
              <Link
                to={datasetUrl({
                  business_line: line,
                  dataset: 'eval',
                  category: filters.category,
                })}
              >
                {t('datasets.part.eval')} {percent(counts.eval / (counts.train + counts.eval))}
              </Link>
            </div>
          )}
        </div>
        {summary.error && <LoadError error={summary.error} retry={summary.refetch} />}
        <PartitionLinks filters={filters} counts={counts} />
        <div className={styles.filters} data-expanded={expanded}>
          <Input.Search
            key={filters.q ?? ''}
            allowClear
            maxLength={200}
            aria-label={t('datasets.search')}
            placeholder={t('datasets.search')}
            defaultValue={filters.q}
            onSearch={(text) => update({ q: text.trim() || undefined })}
          />
          <Button
            className={styles.filterToggle}
            type={activeSelect ? 'primary' : 'default'}
            aria-label={t('datasets.filters')}
            aria-expanded={expanded}
            onClick={() => setExpanded((value) => !value)}
            icon={<SlidersHorizontal size={15} />}
          />
          <Select<string>
            allowClear
            aria-label={t('datasets.category')}
            placeholder={t('datasets.allCategories')}
            value={filters.category}
            options={categories?.map((row) => ({
              value: row.category,
              label: category(row.category),
            }))}
            onChange={(value) => update({ category: value })}
            popupMatchSelectWidth={false}
          />
          <Select<Review>
            allowClear
            aria-label={t('datasets.review')}
            placeholder={t('datasets.allReviews')}
            value={filters.review_status}
            options={(['labeled', 'reviewed'] as const).map((key) => ({
              value: key,
              label: t(`labeling.status.${key}`),
            }))}
            onChange={(value) => update({ review_status: value })}
          />
          <Select<string>
            allowClear
            aria-label={t('datasets.text')}
            placeholder={t('datasets.allText')}
            value={filters.usable?.toString()}
            options={[
              { value: 'true', label: t('datasets.usable') },
              { value: 'false', label: t('datasets.unusable') },
            ]}
            onChange={(value) =>
              update({ usable: value === undefined ? undefined : value === 'true' })
            }
          />
          <Button
            type="text"
            disabled={!hasFilters && page === 1}
            onClick={clear}
            icon={<RotateCcw size={15} />}
          >
            {t('datasets.reset')}
          </Button>
        </div>
        <ReportFilters filters={filters} category={category} />
        {threads.error && <LoadError error={threads.error} retry={threads.refetch} />}
        {threads.isPending && (
          <div className={styles.loading}>
            <Spin />
          </div>
        )}
        {data &&
          (data.items.length ? (
            <>
              <DatasetTable
                key={datasetUrl(filters)}
                items={data.items}
                filters={filters}
                category={category}
                selected={threadId}
              />
              <div className={styles.footer}>
                <span>
                  {counts && counts[dataset] !== data.total
                    ? t('datasets.filtered', {
                        amount: format(data.total),
                        total: format(counts[dataset]),
                      })
                    : t('datasets.matches', { amount: format(data.total) })}
                </span>
                <Pagination
                  size="small"
                  showLessItems
                  showSizeChanger={false}
                  hideOnSinglePage
                  current={page}
                  total={data.total}
                  pageSize={data.page_size}
                  onChange={(value) => update({ page: value })}
                />
              </div>
            </>
          ) : (
            <Empty
              className={styles.empty}
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={t(hasFilters ? 'labeling.empty' : 'datasets.noData')}
            >
              {hasFilters && <Button onClick={clear}>{t('threads.empty.clear')}</Button>}
            </Empty>
          ))}
      </Panel>
      <DetailDrawer threadId={threadId} line={line} onClose={close} category={category} />
    </>
  );
}
