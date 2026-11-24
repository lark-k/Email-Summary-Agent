import { Button, Tooltip } from 'antd';
import { CloudOff, RotateCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import { useThreads } from '@/api/threads';
import { describeError } from '@/app/errorMessage';
import { AnimatedNumber } from '@/components/AnimatedNumber';
import { PageHeader } from '@/components/PageHeader';
import { Panel } from '@/components/Panel';
import { StatusScreen } from '@/components/StatusScreen';

import type { ListState } from './listState';
import { activeFilters, NO_FILTERS, readListState, writeListState } from './listState';
import { ThreadFilters, ThreadSearch } from './ThreadFilters';
import styles from './ThreadsPage.module.css';
import { ThreadTable } from './ThreadTable';

/** Every customer conversation; filters, sort and page live in the URL, so a view can be shared. */
export function ThreadsPage() {
  const { t } = useTranslation();
  const [search, setSearch] = useSearchParams();
  const state = readListState(search);
  const threads = useThreads(state);
  const filtered = activeFilters(state) > 0;

  const update = (changes: Partial<ListState>) => {
    // A narrower or wider list starts again from its first page.
    const page = 'page' in changes ? changes.page : 1;
    setSearch(writeListState({ ...state, ...changes, page: page ?? 1 }), { replace: true });
  };
  const clear = () => update(NO_FILTERS);

  return (
    <>
      <PageHeader title={t('pages.threads.title')} description={t('pages.threads.description')} />

      <Panel index={0} className={styles.panel} aria-labelledby="threads-heading">
        <header className={styles.head}>
          <div className={styles.headText}>
            <h2 id="threads-heading" className={styles.heading}>
              {threads.data ? (
                <>
                  <AnimatedNumber value={threads.data.total} className={styles.total} />
                  <span>{t('threads.total', { count: threads.data.total })}</span>
                </>
              ) : (
                t('pages.threads.title')
              )}
            </h2>
            <p className={styles.sortHint}>{t(`threads.sortedBy.${state.sort}.${state.order}`)}</p>
          </div>
          <ThreadSearch value={state.q} onChange={(q) => update({ q })} />
          <Tooltip title={t('threads.refresh')}>
            <Button
              type="text"
              className={styles.refresh}
              icon={<RotateCw size={16} data-spinning={threads.isFetching || undefined} />}
              aria-label={t('threads.refresh')}
              onClick={() => void threads.refetch()}
            />
          </Tooltip>
        </header>

        <ThreadFilters value={state} onChange={update} />

        {threads.error && !threads.data ? (
          <StatusScreen
            icon={CloudOff}
            tone="danger"
            title={t('threads.error.title')}
            description={describeError(threads.error, t)}
            actions={
              <>
                <Button
                  type="primary"
                  loading={threads.isFetching}
                  onClick={() => void threads.refetch()}
                >
                  {t('threads.error.retry')}
                </Button>
                {filtered && <Button onClick={clear}>{t('threads.error.clear')}</Button>}
              </>
            }
          />
        ) : (
          <div
            data-refreshing={threads.isPlaceholderData || undefined}
            className={styles.tableWrap}
          >
            <ThreadTable
              state={state}
              data={threads.data}
              loading={threads.isPending}
              filtered={filtered}
              onChange={update}
              emptyAction={
                filtered ? <Button onClick={clear}>{t('threads.empty.clear')}</Button> : undefined
              }
            />
          </div>
        )}
      </Panel>
    </>
  );
}
