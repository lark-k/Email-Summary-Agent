import { Button, Empty, Input, Pagination, Select, Spin } from 'antd';
import {
  ArrowLeft,
  Download,
  FlaskConical,
  GitCompareArrows,
  RotateCcw,
  SlidersHorizontal,
} from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, Navigate, useLocation, useNavigate, useSearchParams } from 'react-router';

import { useDatasetSummary } from '@/api/datasets';
import {
  type Exclusion,
  type Selection,
  type TrainingFilters,
  type TrainingView,
  useTrainingRows,
} from '@/api/trainingExports';
import { PageHeader } from '@/components/PageHeader';
import { Panel } from '@/components/Panel';

import { datasetUrl, evaluationUrl, positiveId, useDisplay } from './datasetState';
import { DetailDrawer } from './DatasetThreads';
import { ExportActions, ExportScope } from './ExportActions';
import { LineSwitch, LoadError } from './shared';
import { readTraining, shortVersion, trainingUrl } from './trainingState';
import { SelectionContext, TrainingTable, UncomparedLabels } from './TrainingTable';
import common from './Datasets.module.css';
import styles from './Training.module.css';

function OutcomeLinks({ filters, data }: { filters: TrainingFilters; data: Selection }) {
  const { t } = useTranslation();
  const { format } = useDisplay(filters.business_line);
  const excluded = Object.values(data.reasons).reduce((n, v) => n + v, 0);
  const links = [
    [undefined, 'all', data.included + excluded],
    ['included', data.batch ? 'exported' : 'eligible', data.included],
    ['priority', 'priority', data.priority],
    ['excluded', data.batch ? 'excluded' : 'skip', excluded],
  ] as const;
  return (
    <nav className={common.partitions} aria-label={t('training.outcome')}>
      {links.map(([outcome, key, count]) => {
        const active = filters.outcome === outcome;
        return (
          <div key={key} data-active={active}>
            <Link
              to={trainingUrl({ ...filters, outcome, page: undefined, reason: undefined })}
              aria-current={active ? 'page' : undefined}
            >
              {t(`training.${key}`)} <strong>{format(count)}</strong>
            </Link>
          </div>
        );
      })}
    </nav>
  );
}

export function TrainingPage({ view }: { view: TrainingView }) {
  const { t } = useTranslation();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const filters = readTraining(params, view);
  const { business_line: line, batch_id, page = 1 } = filters;
  const threadId = positiveId(params.get('thread'));
  const summary = useDatasetSummary(line);
  const categories = summary.error ? undefined : summary.data?.categories;
  const { category, format } = useDisplay(line, categories);
  const results = useTrainingRows(filters);
  const data = results.error ? undefined : results.data;
  const selection = data && 'reasons' in data ? data : undefined;
  const comparison = data && 'versions' in data ? data : undefined;
  const context = data?.items.find((item) => item.thread_id === threadId);
  const [expanded, setExpanded] = useState(false);
  const comparing = view === 'disagreements';
  const other = comparing ? 'exports' : 'disagreements';
  const base = { business_line: line, view, batch_id };
  const selected = !!(
    filters.category ||
    filters.model_version ||
    filters.predicted ||
    filters.reason
  );
  const filtered = !!(selected || filters.q || filters.outcome);
  const uncompared =
    !filtered && comparison?.compared === 0
      ? categories?.filter((row) => row.train || row.eval || row.pending || row.isolated)
      : undefined;
  const update = (changes: Partial<TrainingFilters>) =>
    navigate(trainingUrl({ ...filters, page: undefined, ...changes }));
  const clear = () => navigate(trainingUrl(base));
  const options = categories?.map(({ category: code }) => ({ value: code, label: category(code) }));
  const empty = filtered
    ? 'labeling.empty'
    : comparing
      ? comparison?.compared
        ? 'training.allAgree'
        : 'training.noCompared'
      : 'datasets.noData';
  const close = () => {
    if (location.state?.fromDatasetList) void navigate(-1);
    else void navigate(trainingUrl(filters), { replace: true });
  };
  if (data && !threadId && page > 1 && !data.items.length) {
    return (
      <Navigate
        replace
        to={trainingUrl({ ...filters, page: Math.max(1, Math.ceil(data.total / data.page_size)) })}
      />
    );
  }

  return (
    <>
      <PageHeader
        title={t(`training.${view}`)}
        description={t(comparing ? 'training.compareNote' : 'training.exportNote')}
        extra={
          <div className={styles.shortcuts}>
            <Button
              icon={<ArrowLeft size={15} />}
              onClick={() => navigate(datasetUrl({ business_line: line, dataset: 'train' }))}
            >
              {t('training.back')}
            </Button>
            <Button
              icon={comparing ? <Download size={15} /> : <GitCompareArrows size={15} />}
              onClick={() => navigate(trainingUrl({ view: other, business_line: line }))}
            >
              {t(`training.${other}`)}
            </Button>
            {!comparing && (
              <Button
                icon={<FlaskConical size={15} />}
                onClick={() => navigate(evaluationUrl(line))}
              >
                {t('modelEval.title')}
              </Button>
            )}
          </div>
        }
      />
      <Panel index={0} className={common.panel} data-fill-viewport>
        <div className={common.toolbar}>
          <LineSwitch
            line={line}
            // A second click must use the selected line even before its data arrives.
            onChange={(business_line) =>
              navigate(trainingUrl({ business_line, view }), { flushSync: true })
            }
          />
          {comparing ? (
            comparison && (
              <span className={styles.comparison}>
                {t('training.compared', { amount: format(comparison.compared) })} ·{' '}
                <strong>
                  {t('training.mismatches', { amount: format(comparison.mismatches) })}
                </strong>
              </span>
            )
          ) : (
            <ExportActions
              key={`${line}-${batch_id}`}
              line={line}
              batchId={batch_id}
              data={selection}
            />
          )}
        </div>
        {summary.error && <LoadError error={summary.error} retry={summary.refetch} />}
        {selection && <OutcomeLinks filters={filters} data={selection} />}
        {uncompared?.length ? (
          <UncomparedLabels line={line} rows={uncompared} />
        ) : (
          <div
            className={`${common.filters} ${!comparing ? styles.exportFilters : ''}`}
            data-expanded={expanded}
          >
            <Input.Search
              key={filters.q ?? ''}
              allowClear
              maxLength={200}
              aria-label={t('datasets.search')}
              placeholder={t('datasets.search')}
              defaultValue={filters.q}
              onSearch={(q) => update({ q: q.trim() || undefined })}
            />
            <Button
              className={common.filterToggle}
              icon={<SlidersHorizontal size={15} />}
              aria-label={t('datasets.filters')}
              aria-expanded={expanded}
              type={selected ? 'primary' : 'default'}
              onClick={() => setExpanded((value) => !value)}
            />
            <Select<string>
              allowClear
              aria-label={t('datasets.final')}
              placeholder={t('datasets.final')}
              popupMatchSelectWidth={false}
              options={options}
              value={filters.category}
              onChange={(category) => update({ category })}
            />
            {comparing ? (
              <>
                <Select<string>
                  allowClear
                  aria-label={t('training.model')}
                  placeholder={t('training.model')}
                  popupMatchSelectWidth={false}
                  options={options}
                  value={filters.predicted}
                  onChange={(predicted) => update({ predicted })}
                />
                <Select<string>
                  allowClear
                  aria-label={t('training.modelVersion')}
                  placeholder={t('training.latest')}
                  showSearch={{ optionFilterProp: 'value' }}
                  value={filters.model_version}
                  options={comparison?.versions.map((value) => ({
                    value,
                    label: shortVersion(value),
                    title: value,
                  }))}
                  onChange={(model_version) => update({ model_version })}
                />
              </>
            ) : (
              <Select<Exclusion>
                allowClear
                aria-label={t('training.reason')}
                placeholder={t('training.reason')}
                value={filters.reason}
                popupMatchSelectWidth={false}
                options={Object.entries(selection?.reasons ?? {}).map(([key, n]) => ({
                  value: key as Exclusion,
                  label: `${t(`training.reasons.${key as Exclusion}`)} (${format(n)})`,
                }))}
                onChange={(reason) => update({ reason, outcome: reason ? 'excluded' : undefined })}
              />
            )}
            <Button
              type="text"
              disabled={!filtered && page === 1}
              onClick={clear}
              icon={<RotateCcw size={15} />}
            >
              {t('datasets.reset')}
            </Button>
          </div>
        )}
        {selection && <ExportScope data={selection} line={line} />}
        {results.error && <LoadError error={results.error} retry={results.refetch} />}
        {results.isPending && (
          <div className={common.loading}>
            <Spin />
          </div>
        )}
        {data &&
          !uncompared?.length &&
          (data.items.length ? (
            <>
              <TrainingTable
                key={trainingUrl(filters)}
                filters={filters}
                items={data.items}
                selected={threadId}
                category={category}
              />
              <div className={common.footer}>
                <span>{t('datasets.matches', { amount: format(data.total) })}</span>
                <Pagination
                  size="small"
                  showLessItems
                  showSizeChanger={false}
                  hideOnSinglePage
                  current={page}
                  total={data.total}
                  pageSize={data.page_size}
                  onChange={(page) => update({ page })}
                />
              </div>
            </>
          ) : (
            <Empty
              className={common.empty}
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={t(empty)}
            >
              {filtered && <Button onClick={clear}>{t('threads.empty.clear')}</Button>}
            </Empty>
          ))}
      </Panel>
      <DetailDrawer
        threadId={threadId}
        line={line}
        category={category}
        onClose={close}
        context={
          context && <SelectionContext item={context} filters={filters} category={category} />
        }
      />
    </>
  );
}
