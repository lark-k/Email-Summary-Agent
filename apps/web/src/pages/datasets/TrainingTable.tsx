import { Tag } from 'antd';
import dayjs from 'dayjs';
import { ChevronRight, Info } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { BusinessLine } from '@/api/annotations';
import type { CategoryStats } from '@/api/datasets';
import type { TrainingFilters, TrainingRow } from '@/api/trainingExports';

import { datasetUrl, partitions, useDisplay } from './datasetState';
import { Decision } from './DatasetThreads';
import { shortVersion, trainingUrl } from './trainingState';
import common from './Datasets.module.css';
import styles from './Training.module.css';

type Category = (code: string) => string;

// With no comparable predictions at all, show the labels we do have. Keep
// these separate from actual mismatches and from filtered search results.
export function UncomparedLabels({ line, rows }: { line: BusinessLine; rows: CategoryStats[] }) {
  const { t } = useTranslation();
  const { category, format, percent } = useDisplay(line, rows);
  const sets = partitions(line).filter((set) => rows.some((row) => row[set]));
  const counts = rows
    .map((row) => ({ row, total: sets.reduce((n, set) => n + row[set], 0) }))
    .sort((a, b) => b.total - a.total);
  const amount = counts.reduce((n, item) => n + item.total, 0);
  return (
    <div className={`${common.scroll} ${styles.uncompared}`}>
      <div className={common.explainer}>
        <Info size={16} aria-hidden />
        <span>
          {t('training.uncompared', { amount: format(amount) })}{' '}
          {line === 'license' && t('datasets.scope.license')}
        </span>
      </div>
      <table className={common.coverage} aria-label={t('training.labelShare')}>
        <thead>
          <tr>
            <th scope="col">{t('datasets.final')}</th>
            <th scope="col">{t('training.labelShare')}</th>
            <th scope="col">{t('datasets.total')}</th>
            {sets.map((set) => (
              <th key={set} scope="col">
                {t(`datasets.part.${set}`)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {counts.map(({ row, total }) => (
            <tr key={row.category}>
              <th scope="row">{category(row.category)}</th>
              <td className={styles.share}>
                <div>
                  <span className={common.split} aria-hidden>
                    <span style={{ width: `${(total / amount) * 100}%` }} />
                  </span>
                  {percent(total / amount)}
                </div>
              </td>
              <td data-label={t('datasets.total')}>{format(total)}</td>
              {sets.map((dataset) => {
                const name = t(`datasets.part.${dataset}`);
                return (
                  <td key={dataset} data-label={name}>
                    {row[dataset] ? (
                      <Link
                        aria-label={[category(row.category), name, format(row[dataset])].join(
                          ' · ',
                        )}
                        to={datasetUrl({ business_line: line, dataset, category: row.category })}
                      >
                        {format(row[dataset])}
                      </Link>
                    ) : (
                      <span className={common.zero}>0</span>
                    )}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function OutcomeLabel({ item, batch }: { item: TrainingRow; batch: boolean }) {
  const { t } = useTranslation();
  if (item.reason)
    return (
      <span className={styles.omitted}>
        {t(batch ? 'training.excluded' : 'training.skip')}
        <small>{t(`training.reasons.${item.reason}`)}</small>
      </span>
    );
  return (
    <>
      <Tag color={item.disagrees ? 'geekblue' : 'success'}>
        {t(
          batch ? 'training.exported' : item.disagrees ? 'training.priority' : 'training.eligible',
        )}
      </Tag>
      {item.position && <small>{t('training.row', { position: item.position })}</small>}
    </>
  );
}

interface Props {
  filters: TrainingFilters;
  category: Category;
}

function HumanTarget({ item, filters, category }: Props & { item: TrainingRow }) {
  const line = filters.business_line;
  return (
    <Decision
      item={{
        category: item.category,
        platform_name: line === 'license' ? item.subtype : null,
        platform_name_zh: item.platform_name_zh,
      }}
      line={line}
      category={category}
    />
  );
}

export function TrainingTable({
  items,
  filters,
  category,
  selected,
}: Props & { items: TrainingRow[]; selected?: number }) {
  const { t } = useTranslation();
  const comparing = filters.view === 'disagreements';
  return (
    <div className={common.scroll}>
      <table className={`${common.threads} ${styles.table}`}>
        <thead>
          <tr>
            <th scope="col">{t('datasets.conversation')}</th>
            <th scope="col">{t('datasets.final')}</th>
            <th scope="col">{t('training.model')}</th>
            <th scope="col">{t(comparing ? 'training.modelVersion' : 'datasets.set')}</th>
            <th scope="col">{t(comparing ? 'training.source' : 'datasets.group')}</th>
            <th scope="col">{t('training.outcome')}</th>
            <th scope="col" aria-label={t('datasets.detail')} />
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.thread_id} data-selected={selected === item.thread_id}>
              <th scope="row">
                <Link
                  to={trainingUrl(filters, item.thread_id)}
                  state={{ fromDatasetList: true }}
                  className={common.subject}
                  title={item.subject ?? undefined}
                >
                  <span>{item.subject || t('threads.noSubject')}</span>
                  <small>#{item.thread_id}</small>
                </Link>
              </th>
              <td data-label={t('training.human')}>
                <HumanTarget item={item} filters={filters} category={category} />
              </td>
              <td data-label={t('training.model')}>
                <span className={item.disagrees ? styles.different : undefined}>
                  {item.predicted_category
                    ? category(item.predicted_category)
                    : t('training.noPrediction')}
                </span>
              </td>
              {comparing ? (
                <>
                  <td
                    title={item.model_version ?? undefined}
                    data-label={t('training.modelVersion')}
                  >
                    <code>{item.model_version && shortVersion(item.model_version)}</code>
                    {item.predicted_at && (
                      <small>{dayjs(item.predicted_at).format('YYYY-MM-DD HH:mm')}</small>
                    )}
                  </td>
                  <td>
                    {item.prediction_source && t(`training.sources.${item.prediction_source}`)}
                    <small>{t(`datasets.part.${item.dataset}`)}</small>
                  </td>
                </>
              ) : (
                <>
                  <td>
                    <span className={common.set} data-set={item.dataset}>
                      {t(`datasets.part.${item.dataset}`)}
                    </span>
                  </td>
                  <td data-label={t('datasets.group')}>
                    {item.group_id ? `#${item.group_id}` : '–'}
                    {filters.business_line === 'license' &&
                      item.fold !== null &&
                      item.dataset === 'train' && (
                        <small>{t('datasets.fold', { fold: item.fold })}</small>
                      )}
                  </td>
                </>
              )}
              <td>
                {comparing && !item.reason ? (
                  <Tag color="success">{t('training.eligible')}</Tag>
                ) : (
                  <OutcomeLabel item={item} batch={!!filters.batch_id} />
                )}
              </td>
              <td className={common.chevron}>
                <ChevronRight size={16} aria-hidden />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function SelectionContext({ item, category, filters }: Props & { item: TrainingRow }) {
  const { t } = useTranslation();
  return (
    <section className={styles.snapshot}>
      <strong>
        {filters.batch_id
          ? t('training.batch', { id: filters.batch_id })
          : t(`training.${filters.view}`)}
      </strong>
      <div>
        <span>
          {t('datasets.final')} · <HumanTarget item={item} filters={filters} category={category} />
        </span>
        <span>
          {t('training.model')} ·{' '}
          {item.predicted_category ? category(item.predicted_category) : t('training.noPrediction')}
        </span>
        {filters.view === 'exports' && <OutcomeLabel item={item} batch={!!filters.batch_id} />}
      </div>
      {item.model_version && (
        <p>
          {t('training.modelVersion')} · <code>{item.model_version}</code>
        </p>
      )}
      {filters.batch_id && <p>{t('training.currentNote')}</p>}
    </section>
  );
}
