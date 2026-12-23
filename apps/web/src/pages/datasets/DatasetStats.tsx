import { Spin } from 'antd';
import { Check, Info } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { BusinessLine, Purpose } from '@/api/annotations';
import { type CategoryStats, type Counts, type Dataset, useDatasetSummary } from '@/api/datasets';

import { datasetUrl, totals, useDisplay } from './datasetState';
import { LineSwitch, LoadError, SplitBar } from './shared';
import styles from './Datasets.module.css';

function Gaps({ row, line }: { row: CategoryStats; line: BusinessLine }) {
  const { t } = useTranslation();
  if (!row.train_gap && !row.eval_gap)
    return (
      <span className={styles.met}>
        <Check size={14} />
        {t('datasets.met')}
      </span>
    );
  return (
    <span className={styles.gaps}>
      {!!row.train_gap && <span>{t(`datasets.trainGap.${line}`, { amount: row.train_gap })}</span>}
      {!!row.eval_gap && <span>{t('datasets.evalGap', { amount: row.eval_gap })}</span>}
    </span>
  );
}

interface Props {
  initialLine: BusinessLine;
  onSelect: () => void;
}

export default function DatasetStats({ initialLine, onSelect }: Props) {
  const { t } = useTranslation();
  const [line, setLine] = useState(initialLine);
  const query = useDatasetSummary(line);
  const data = query.error ? undefined : query.data;
  const { category, format, percent } = useDisplay(line, data?.categories);
  const minimum = data?.categories.find((row) => row.train_minimum)?.train_minimum;
  const gaps = data?.categories.filter((row) => row.train_gap || row.eval_gap).length ?? 0;
  const platform = line === 'platform';

  function statsRow(counts: Counts, row?: CategoryStats) {
    const name = row ? category(row.category) : t('datasets.total');
    const denominator = counts.train + counts.eval;
    function link(dataset: Dataset, usable = false, share = false) {
      const value = usable
        ? dataset === 'train'
          ? counts.train_with_text
          : counts.eval_with_text
        : counts[dataset];
      const text = share ? (denominator ? percent(value / denominator) : '–') : format(value);
      if (!value) return <span className={styles.zero}>{text}</span>;
      const label = [name, t(`datasets.part.${dataset}`), usable && t('datasets.usable'), text]
        .filter(Boolean)
        .join(' · ');
      return (
        <Link
          aria-label={label}
          to={datasetUrl({
            business_line: line,
            dataset,
            category: row?.category,
            usable: usable || undefined,
          })}
          onClick={onSelect}
        >
          {text}
        </Link>
      );
    }
    function countCell(dataset: Purpose) {
      return (
        <td data-label={t(dataset === 'train' ? 'datasets.trainCounts' : 'datasets.evalCounts')}>
          {link(dataset)}
          <span className={styles.separator}> / </span>
          {link(dataset, true)}
        </td>
      );
    }
    return (
      <tr key={row?.category ?? 'total'} className={row ? undefined : styles.total}>
        <th scope="row">{name}</th>
        {countCell('train')}
        {countCell('eval')}
        <td className={styles.ratio}>
          <div>
            <span>{link('train', false, true)}</span>
            <span>{link('eval', false, true)}</span>
          </div>
          <SplitBar counts={counts} />
        </td>
        <td data-label={t('datasets.part.pending')}>{link('pending')}</td>
        {platform && <td data-label={t('datasets.part.isolated')}>{link('isolated')}</td>}
        <td data-label={t('datasets.gap')}>
          {row ? <Gaps row={row} line={line} /> : t('datasets.shortfall', { amount: gaps })}
        </td>
      </tr>
    );
  }

  return (
    <div className={styles.stats}>
      <div className={styles.toolbar}>
        <LineSwitch line={line} onChange={setLine} />
        <span className={styles.muted}>{t('datasets.drill')}</span>
      </div>
      {query.error && <LoadError error={query.error} retry={query.refetch} />}
      {query.isPending && <Spin />}
      {data && (
        <>
          <div className={styles.explainer}>
            <Info size={16} />
            <div>
              <div>
                {t(`datasets.minimum.${line}`, { train: minimum, evaluation: data.eval_minimum })}
              </div>
              <div>
                {t('datasets.denominator')} {t(`datasets.scope.${line}`)}
              </div>
            </div>
          </div>
          <table className={styles.coverage}>
            <thead>
              <tr>
                <th scope="col">{t('datasets.category')}</th>
                <th scope="col">{t('datasets.trainCounts')}</th>
                <th scope="col">{t('datasets.evalCounts')}</th>
                <th scope="col">{t('datasets.split')}</th>
                <th scope="col">{t('datasets.part.pending')}</th>
                {platform && <th scope="col">{t('datasets.part.isolated')}</th>}
                <th scope="col">{t('datasets.gap')}</th>
              </tr>
            </thead>
            <tbody>
              {statsRow(totals(data.categories))}
              {data.categories.map((row) => statsRow(row, row))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}
