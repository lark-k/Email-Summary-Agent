import { Tooltip } from 'antd';
import dayjs from 'dayjs';
import type { CSSProperties } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation } from 'react-router';

import type { DigestItem } from '@/api/digests';
import { CategoryTag, GroupTags, StatusBadge } from '@/components/ThreadBadges';
import { useCurrentLanguage } from '@/i18n/useLanguage';
import { hueOf, initials, summaryIn } from '@/pages/threads/text';

import styles from './DigestPage.module.css';

interface DigestItemListProps {
  items: DigestItem[];
  /** Category names by code, for lists that mix categories. */
  categoryNames?: Map<string, string>;
  /** `day` shows the time of the latest customer mail, `week` its date. */
  when: 'day' | 'week';
}

/** Threads as the digest email lists them, each opening its thread. */
export function DigestItemList({ items, categoryNames, when }: DigestItemListProps) {
  const { t } = useTranslation();
  const language = useCurrentLanguage();
  const location = useLocation();
  const from = location.pathname + location.search;

  return (
    <ul className={styles.items}>
      {items.map((item) => {
        const at = dayjs(item.last_customer_message_at);
        const summary = summaryIn(item, language);
        return (
          <li key={item.thread_id} className={styles.item}>
            <span
              className={styles.avatar}
              style={{ '--hue': hueOf(item.customer) } as CSSProperties}
              aria-hidden="true"
            >
              {initials(item.customer)}
            </span>
            <div className={styles.itemBody}>
              <div className={styles.itemHead}>
                <Link
                  to={`/threads/${item.thread_id}`}
                  state={{ from }}
                  className={styles.itemSubject}
                >
                  {item.subject || t('threads.noSubject')}
                </Link>
                <Tooltip title={at.format(t('threads.formats.full'))}>
                  <time className={styles.itemTime} dateTime={item.last_customer_message_at}>
                    {at.format(t(when === 'day' ? 'digests.formats.time' : 'threads.formats.day'))}
                  </time>
                </Tooltip>
              </div>
              <div className={styles.itemMeta}>
                <span className={styles.itemCustomer}>
                  {item.customer || t('threads.unknownCustomer')}
                </span>
                {categoryNames && (
                  <CategoryTag
                    code={item.category}
                    name={categoryNames.get(item.category) ?? item.category}
                    pending={item.pending}
                  />
                )}
                <StatusBadge status={item.status} />
                <GroupTags groups={item.groups} />
              </div>
              <p className={styles.itemSummary} data-empty={!summary || undefined}>
                {summary || (item.pending ? t('digests.item.pending') : t('digests.item.none'))}
              </p>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
