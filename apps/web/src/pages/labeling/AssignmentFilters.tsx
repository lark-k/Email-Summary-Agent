import { Progress, Select } from 'antd';
import { useTranslation } from 'react-i18next';

import {
  REVIEW_STATUSES,
  type BusinessLine,
  type ResultCounts,
  type ReviewStatus,
} from '@/api/annotations';
import type { AnnotationBatch, AssignmentPage, Filters } from '@/api/assignments';

import styles from './LabelingPage.module.css';

interface FilterProps {
  filters: Filters;
  batches: AnnotationBatch[];
  onChange: (filters: Filters) => void;
}

export type ThreadFilters = { status?: ReviewStatus; business_line?: BusinessLine };

export function ConversationFilters({
  filters,
  onChange,
}: {
  filters: ThreadFilters;
  onChange: (next: ThreadFilters) => void;
}) {
  const { t } = useTranslation();
  const unresolved = (status?: ReviewStatus) => status === 'unlabeled' || status === 'disputed';
  return (
    <>
      <Select
        className={styles.filter}
        allowClear
        placeholder={t('labeling.all')}
        aria-label={t('labeling.all')}
        options={REVIEW_STATUSES.map((value) => ({
          value,
          label: t(`labeling.status.${value}`),
        }))}
        value={filters.status}
        onChange={(status?: ReviewStatus) =>
          onChange({
            status,
            business_line: unresolved(status) ? undefined : filters.business_line,
          })
        }
      />
      <Select
        className={styles.filter}
        allowClear
        aria-label={t('assignments.resultFilter')}
        placeholder={t('assignments.allResults')}
        value={filters.business_line}
        options={(['platform', 'license'] as const).map((line) => ({
          value: line,
          label: t(`assignments.${line}`),
        }))}
        onChange={(business_line?: BusinessLine) =>
          onChange({
            business_line,
            status: business_line && unresolved(filters.status) ? undefined : filters.status,
          })
        }
      />
    </>
  );
}

const results = ['unlabeled', 'platform', 'license', 'disputed'] as const;

export function ResultSummary({ counts }: { counts: ResultCounts }) {
  const { t, i18n } = useTranslation();
  const format = new Intl.NumberFormat(i18n.language);
  return (
    <div className={styles.results} aria-label={t('assignments.results')} role="group">
      {results.map((key) => (
        <span key={key} data-kind={key}>
          {key === 'unlabeled' || key === 'disputed'
            ? t(`labeling.status.${key}`)
            : t(`assignments.${key}`)}{' '}
          <strong>{format.format(counts[key])}</strong>
        </span>
      ))}
    </div>
  );
}

export function AssignmentFilters({ filters, batches, onChange }: FilterProps) {
  const { t } = useTranslation();
  const selected = filters.batch_id ?? batches.find((batch) => batch.name === filters.batch)?.id;
  return (
    <>
      <Select
        className={styles.batchFilter}
        allowClear
        showSearch={{ optionFilterProp: 'label' }}
        aria-label={t('assignments.batch')}
        placeholder={t('assignments.allBatches')}
        value={selected}
        options={batches.map(({ id, name }) => ({ value: id, label: name }))}
        onChange={(batch_id?: number) => onChange({ ...filters, batch: undefined, batch_id })}
      />
      <Select
        className={styles.filter}
        allowClear
        aria-label={t('assignments.resultFilter')}
        placeholder={t('assignments.allResults')}
        value={filters.business_line ?? filters.status}
        options={results.map((key) => ({
          value: key,
          label:
            key === 'unlabeled' || key === 'disputed'
              ? t(`labeling.status.${key}`)
              : t(`assignments.${key}`),
        }))}
        onChange={(value?: keyof ResultCounts) =>
          onChange({
            ...filters,
            business_line: value === 'platform' || value === 'license' ? value : undefined,
            status: value === 'unlabeled' || value === 'disputed' ? value : undefined,
          })
        }
      />
    </>
  );
}

export function AssignmentProgress({ data }: { data: AssignmentPage }) {
  const { t } = useTranslation();
  return (
    <div className={styles.progress} role="status">
      <div className={styles.meta}>
        <strong>{t('assignments.progress', { done: data.labeled, total: data.total })}</strong>
        <span>{t('assignments.reviewed', { reviewed: data.reviewed })}</span>
      </div>
      <Progress
        size="small"
        showInfo={false}
        percent={data.total ? Math.floor((100 * data.labeled) / data.total) : 0}
      />
    </div>
  );
}
