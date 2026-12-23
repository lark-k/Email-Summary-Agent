import { Drawer, Spin, Tag } from 'antd';
import dayjs from 'dayjs';
import { ArrowUpRight, ChevronRight, Info } from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { BusinessLine } from '@/api/annotations';
import { type DatasetThread, type Filters, useDatasetDetail } from '@/api/datasets';
import { useIsAdmin } from '@/api/session';

import { datasetUrl } from './datasetState';
import { LoadError, TextStatus } from './shared';
import styles from './Datasets.module.css';

type Category = (code: string) => string;

export function Decision({
  item,
  line,
  category,
}: {
  item: Pick<DatasetThread, 'category' | 'platform_name' | 'platform_name_zh'>;
  line: BusinessLine;
  category: Category;
}) {
  const { t, i18n } = useTranslation();
  const original = (i18n.language === 'zh-CN' && item.platform_name_zh) || item.platform_name;
  if (line === 'license' && original)
    return (
      <span className={styles.negative}>
        {t('datasets.originalPlatform', { category: original })}
        <small>{t('datasets.negative')}</small>
      </span>
    );
  return <span>{line === 'platform' && original ? original : category(item.category)}</span>;
}

interface TableProps {
  items: DatasetThread[];
  filters: Filters;
  category: Category;
  selected?: number;
}

export function DatasetTable({ items, filters, category, selected }: TableProps) {
  const { t } = useTranslation();
  return (
    <div className={styles.scroll}>
      <table className={styles.threads}>
        <thead>
          <tr>
            <th scope="col">{t('datasets.conversation')}</th>
            <th scope="col">{t('datasets.time')}</th>
            <th scope="col">{t('datasets.set')}</th>
            <th scope="col">{t('datasets.final')}</th>
            <th scope="col">{t('datasets.review')}</th>
            <th scope="col">{t('datasets.text')}</th>
            <th scope="col" aria-label={t('datasets.detail')} />
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.thread_id} data-selected={item.thread_id === selected}>
              <th scope="row">
                <Link
                  to={datasetUrl(filters, item.thread_id)}
                  state={{ fromDatasetList: true }}
                  className={styles.subject}
                  title={item.subject ?? undefined}
                >
                  <span>{item.subject || t('threads.noSubject')}</span>
                  <small>#{item.thread_id}</small>
                </Link>
              </th>
              <td className={styles.date}>
                {item.last_at ? (
                  <time dateTime={item.last_at}>
                    {dayjs(item.last_at).format('YYYY-MM-DD HH:mm')}
                  </time>
                ) : (
                  '–'
                )}
              </td>
              <td>
                <span className={styles.set} data-set={item.dataset}>
                  {t(`datasets.part.${item.dataset}`)}
                </span>
              </td>
              <td>
                <Decision item={item} line={filters.business_line} category={category} />
              </td>
              <td className={styles.review}>{t(`labeling.status.${item.review_status}`)}</td>
              <td>
                <TextStatus value={item.availability} />
              </td>
              <td className={styles.chevron}>
                <ChevronRight size={16} aria-hidden="true" />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

interface DrawerProps {
  context?: ReactNode;
  threadId?: number;
  line: BusinessLine;
  onClose: () => void;
  category: Category;
}

export function DetailDrawer({ threadId, line, onClose, category, context }: DrawerProps) {
  const { t } = useTranslation();
  const admin = useIsAdmin();
  const query = useDatasetDetail(line, threadId);
  const item = query.error ? undefined : query.data;
  const date = (value: string) => dayjs(value).format(t('threads.formats.dateTime'));
  return (
    <Drawer
      open={threadId !== undefined}
      onClose={onClose}
      size={740}
      destroyOnHidden
      title={t('datasets.detail')}
      extra={
        admin &&
        item && (
          <Link
            className={styles.original}
            to={`/threads/${item.thread_id}`}
            target="_blank"
            rel="noopener noreferrer"
          >
            {t('datasets.original')} <ArrowUpRight size={15} />
          </Link>
        )
      }
    >
      {context}
      {query.error && <LoadError error={query.error} retry={query.refetch} />}
      {query.isPending && <Spin />}
      {item && (
        <div className={styles.detail}>
          <div className={styles.meta}>
            <span>#{item.thread_id}</span>
            <Tag color="geekblue">
              {t(`datasets.${line}`)} · {t(`datasets.part.${item.dataset}`)}
            </Tag>
            <TextStatus value={item.availability} />
          </div>
          <h2>{item.subject || t('threads.noSubject')}</h2>
          <div className={styles.explainer}>
            <Info size={16} />
            <div>
              <div>{t(`datasets.membership.${item.membership}`)}</div>
              {item.availability !== 'available' && (
                <div>{t(`datasets.reason.${item.availability}`)}</div>
              )}
              {item.availability === 'available' &&
                item.dataset === 'eval' &&
                item.messages.some((m) => m.expired) && <div>{t('datasets.frozen')}</div>}
            </div>
          </div>
          <dl className={styles.facts}>
            <div>
              <dt>{t('datasets.final')}</dt>
              <dd>
                <Decision item={item} line={line} category={category} />
              </dd>
            </div>
            <div>
              <dt>{t('datasets.review')}</dt>
              <dd>
                {t(`labeling.status.${item.review_status}`)}
                {item.reviewed_by && ` · ${item.reviewed_by}`}
                {item.reviewed_at && <small>{date(item.reviewed_at)}</small>}
              </dd>
            </div>
            <div>
              <dt>{t('datasets.sourceLabel')}</dt>
              <dd>
                {t(`datasets.source.${item.source}`)}
                {item.author && ` · ${item.author}`}
                {item.sources.map((s) => (
                  <small key={`${s.file}:${s.row}`}>
                    {t('datasets.sourceRow', { file: s.file, row: s.row })}
                  </small>
                ))}
              </dd>
            </div>
            <div>
              <dt>{t('datasets.group')}</dt>
              <dd>
                {item.group_id ? `#${item.group_id}` : t('datasets.noGroup')}
                {item.fold !== null && ` · ${t('datasets.fold', { fold: item.fold })}`}
              </dd>
            </div>
            {item.confirmed_at && (
              <div>
                <dt>{t('datasets.confirmed')}</dt>
                <dd>{date(item.confirmed_at)}</dd>
              </div>
            )}
            {item.reason && (
              <div className={styles.note}>
                <dt>{t('labeling.reason')}</dt>
                <dd>{item.reason}</dd>
              </div>
            )}
          </dl>
          <h3>
            {t('datasets.messages')}{' '}
            <span>{t('labeling.messages', { total: item.messages.length })}</span>
          </h3>
          {!item.messages.length && <p className={styles.muted}>{t('labeling.noBody')}</p>}
          {item.messages.map((mail) => (
            <article key={mail.id}>
              <div className={styles.sender}>
                <strong>
                  {mail.sender_kind
                    ? t(`senderKinds.${mail.sender_kind}`)
                    : t('threadDetail.unknownSender')}
                </strong>
                <time dateTime={mail.internal_date}>{date(mail.internal_date)}</time>
              </div>
              <p>
                {mail.expired
                  ? t('datasets.reason.expired')
                  : mail.cleaned_body?.trim() || t('labeling.noBody')}
              </p>
            </article>
          ))}
        </div>
      )}
    </Drawer>
  );
}
