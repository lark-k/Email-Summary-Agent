import { Button, Pagination } from 'antd';
import dayjs from 'dayjs';
import { ChevronDown, ChevronLeft, ChevronRight, ChevronUp, ListFilter } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

import { LABEL_PAGE_SIZE, type LabelThread } from '@/api/annotations';
import type { Assignment } from '@/api/assignments';
import type { Page } from '@/api/client';
import { Panel } from '@/components/Panel';

import type { Cursor } from './cursor';
import { Status } from './LabelForm';
import styles from './LabelingPage.module.css';

type Item = LabelThread | Assignment;

interface Navigation {
  data?: Page<Item>;
  current?: number;
  go: (cursor: Cursor) => void;
}

export function Steps({ data, current, go }: Navigation) {
  const { t, i18n } = useTranslation();
  if (!data || !current) return null;
  const index = data.items.findIndex((item) => item.id === current);
  if (index < 0) return null;
  const { page, page_size, total, items } = data;
  const position = (page - 1) * page_size + index + 1;
  const move = (delta: 1 | -1) => {
    const row = items[index + delta];
    if (row) go({ page, pick: row.id });
    else go({ page: page + delta, pick: delta === -1 ? 'last' : undefined });
  };
  return (
    <nav className={styles.steps} aria-label={t('labeling.navigate')}>
      <Button
        size="small"
        type="text"
        disabled={position <= 1}
        aria-label={t('labeling.previous')}
        title={t('labeling.previous')}
        icon={<ChevronLeft size={16} />}
        onClick={() => move(-1)}
      >
        <span>{t('labeling.previous')}</span>
      </Button>
      <span className={styles.position} aria-live="polite">
        {position.toLocaleString(i18n.language)} / {total.toLocaleString(i18n.language)}
      </span>
      <Button
        size="small"
        type="text"
        disabled={position >= total}
        aria-label={t('labeling.next')}
        title={t('labeling.next')}
        icon={<ChevronRight size={16} />}
        iconPlacement="end"
        onClick={() => move(1)}
      >
        <span>{t('labeling.next')}</span>
      </Button>
    </nav>
  );
}

interface QueueProps extends Navigation {
  title: string;
  children: ReactNode;
}

export function Queue({ title, data, current, go, children }: QueueProps) {
  const { t, i18n } = useTranslation();
  const [expanded, setExpanded] = useState(false);
  const list = useRef<HTMLDivElement>(null);
  const page = data?.page ?? 1;
  useEffect(() => {
    const box = list.current;
    if (!box) return;
    const item = box.querySelector<HTMLElement>('[aria-current="true"]');
    if (!item) {
      box.scrollTop = 0;
      return;
    }
    // Keep complete rows visible when a resize changes how many can fit.
    const start = box.scrollTop;
    const reveal = () => {
      const first = box.firstElementChild;
      if (!box.clientHeight || !(first instanceof HTMLElement)) return;
      const inset = first.offsetTop;
      const bottom = item.offsetTop + item.offsetHeight + inset;
      if (bottom <= start + box.clientHeight) {
        box.scrollTop = Math.min(start, item.offsetTop - inset);
        return;
      }
      // Align the first complete row that still leaves room for the selection.
      let row = first;
      while (
        bottom - row.offsetTop + inset > box.clientHeight &&
        row !== item &&
        row.nextElementSibling instanceof HTMLElement
      ) {
        row = row.nextElementSibling;
      }
      box.scrollTop = row.offsetTop - inset;
    };
    reveal();
    const observer = new ResizeObserver(reveal);
    observer.observe(box);
    return () => observer.disconnect();
  }, [current, page, expanded]);
  const heading = (
    <>
      {title}
      {data && <span className={styles.count}>{data.total.toLocaleString(i18n.language)}</span>}
    </>
  );
  return (
    <>
      <Button
        className={styles.toggle}
        icon={<ListFilter size={16} />}
        aria-controls="labeling-queue"
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
      >
        {heading}
        {expanded ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
      </Button>
      <Panel
        index={0}
        id="labeling-queue"
        className={styles.list}
        data-open={expanded}
        data-short={!data || data.items.length <= 4}
        aria-label={title}
      >
        <div className={styles.queueHead}>
          <h2>{heading}</h2>
          {children}
        </div>
        {!!data?.items.length && (
          <div ref={list} className={styles.threads}>
            {data.items.map((row) => (
              <button
                type="button"
                key={row.id}
                aria-current={current === row.id}
                className={styles.thread}
                onClick={() => {
                  setExpanded(false);
                  go({ page, pick: row.id });
                }}
              >
                <strong title={row.subject ?? undefined}>
                  {row.subject || t('threads.noSubject')}
                </strong>
                <span>
                  <Status status={row.review_status} />
                  {row.business_line && <span>{t(`assignments.${row.business_line}`)}</span>}
                  {'batch' in row ? (
                    <span title={row.batch} className={styles.batch}>
                      {row.batch}
                    </span>
                  ) : (
                    row.last_customer_message_at && (
                      <time>{dayjs(row.last_customer_message_at).format('YYYY-MM-DD')}</time>
                    )
                  )}
                </span>
              </button>
            ))}
          </div>
        )}
        {data && (page > 1 || data.total > LABEL_PAGE_SIZE) && (
          <Pagination
            simple={{ readOnly: true }}
            current={page}
            total={Math.max(data.total, (page - 1) * LABEL_PAGE_SIZE + 1)}
            pageSize={LABEL_PAGE_SIZE}
            showSizeChanger={false}
            onChange={(page) => go({ page })}
          />
        )}
      </Panel>
    </>
  );
}
