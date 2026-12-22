import { Button, Segmented } from 'antd';
import {
  ArrowLeft,
  ChevronsDownUp,
  ChevronsUpDown,
  CloudOff,
  Forward,
  MessagesSquare,
  SearchX,
} from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation, useNavigate, useParams } from 'react-router';

import { useAnnotations } from '@/api/annotations';
import { isApiError } from '@/api/client';
import type { QueueReason } from '@/api/review';
import { isQueueReason } from '@/api/review';
import { useIsAdmin, useMe } from '@/api/session';
import type { MessageDetail, ThreadDetail } from '@/api/threads';
import { useThread } from '@/api/threads';
import { describeError } from '@/app/errorMessage';
import { Panel, PanelHeader } from '@/components/Panel';
import { StatusScreen } from '@/components/StatusScreen';
import {
  CategoryTag,
  CustomerTag,
  GroupTags,
  LicenseTag,
  PriorityBadge,
  StatusBadge,
} from '@/components/ThreadBadges';
import { useCategoryName } from '@/i18n/useCategoryName';

import { AnnotateDialog } from './AnnotateDialog';
import type { AnnotationTarget } from './annotationFields';
import { reviewTarget } from './annotationFields';
import { AnnotationsPanel } from './AnnotationsPanel';
import type { BodyMode } from './bodyMode';
import { BODY_MODES, storeBodyMode, storedBodyMode } from './bodyMode';
import { DetailSidebar } from './DetailSidebar';
import { ForwardDialog } from './ForwardDialog';
import { LicensePanel } from './LicensePanel';
import { ForwardsPanel } from './ForwardsPanel';
import { MessageCard } from './MessageCard';
import { SummaryCard } from './SummaryCard';
import styles from './ThreadDetailPage.module.css';

function parseId(value: string | undefined): number | undefined {
  const id = Number(value);
  return Number.isInteger(id) && id > 0 ? id : undefined;
}

/** Customer mail and the latest kept message start open; other replies and excluded mail closed. */
function initiallyOpen(messages: MessageDetail[]): Set<number> {
  const kept = messages.filter((m) => !m.exclusion);
  const open = kept.filter((m) => m.sender_kind === 'customer').map((m) => m.id);
  const last = kept.at(-1);
  if (last) open.push(last.id);
  return new Set(open);
}

/** What a list puts in the history state when it opens a thread. */
export interface DetailState {
  /** The list address, so going back keeps its filters. */
  from?: string;
  /** A queue reason whose correction opens at once. */
  annotate?: QueueReason;
}

const LISTS = ['/threads', '/review'];

function useBackTo(): string {
  const { state } = useLocation();
  const from = (state as DetailState | null)?.from;
  return typeof from === 'string' && LISTS.some((list) => from.startsWith(list))
    ? from
    : '/threads';
}

/** The correction a list asked to open; asked once, so a reload leaves it closed. */
function useRequestedTarget(thread: ThreadDetail) {
  const location = useLocation();
  const navigate = useNavigate();
  const admin = useIsAdmin();
  const state = location.state as DetailState | null;
  const requested: unknown = state?.annotate;
  const from = state?.from;
  const [target] = useState(() => ({
    annotation: admin && isQueueReason(requested) ? reviewTarget(requested, thread) : null,
    license: admin && requested === 'license_review' && thread.license?.status === 'review',
  }));
  useEffect(() => {
    if (requested === undefined) return;
    void navigate(`${location.pathname}${location.search}`, { replace: true, state: { from } });
  }, [requested, from, navigate, location.pathname, location.search]);
  return target;
}

export function ThreadDetailPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const backTo = useBackTo();
  const id = parseId(useParams().threadId);
  const thread = useThread(id);
  const backLabel = t(
    backTo.startsWith('/review') ? 'threadDetail.backToReview' : 'threadDetail.back',
  );

  const back = (
    <Link to={backTo} className={styles.back}>
      <ArrowLeft size={15} aria-hidden="true" />
      {backLabel}
    </Link>
  );

  const missing = id === undefined || (isApiError(thread.error) && thread.error.status === 404);
  if (missing) {
    return (
      <StatusScreen
        icon={SearchX}
        title={t('threadDetail.notFound.title')}
        description={t('threadDetail.notFound.description')}
        actions={
          <Button type="primary" onClick={() => void navigate(backTo)}>
            {backLabel}
          </Button>
        }
      />
    );
  }

  if (thread.error && !thread.data) {
    return (
      <>
        {back}
        <StatusScreen
          icon={CloudOff}
          tone="danger"
          title={t('threadDetail.error.title')}
          description={describeError(thread.error, t)}
          actions={
            <Button
              type="primary"
              loading={thread.isFetching}
              onClick={() => void thread.refetch()}
            >
              {t('threadDetail.error.retry')}
            </Button>
          }
        />
      </>
    );
  }

  if (!thread.data) {
    return (
      <>
        {back}
        <DetailSkeleton />
      </>
    );
  }

  return (
    <>
      {back}
      <ThreadView key={thread.data.id} thread={thread.data} />
    </>
  );
}

function ThreadView({ thread }: { thread: ThreadDetail }) {
  const { t } = useTranslation();
  const categoryName = useCategoryName();
  const admin = useIsAdmin();
  const me = useMe().data;
  const annotations = useAnnotations(thread.id);
  const requested = useRequestedTarget(thread);
  const [editing, setEditing] = useState<AnnotationTarget | null>(requested.annotation);
  const [forwarding, setForwarding] = useState<{ messageId: number | null }>();
  const [mode, setMode] = useState<BodyMode>(storedBodyMode);
  const [open, setOpen] = useState(() => initiallyOpen(thread.messages));
  const allOpen = thread.messages.every((m) => open.has(m.id));
  const onAnnotate = admin ? setEditing : undefined;
  const active = (annotations.data ?? []).filter((item) => item.status === 'active');
  const editingMessage = editing && 'message' in editing ? editing.message.id : null;

  const changeMode = (next: BodyMode) => {
    setMode(next);
    storeBodyMode(next);
  };
  const toggle = (messageId: number) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (!next.delete(messageId)) next.add(messageId);
      return next;
    });

  return (
    <>
      <header className={styles.header}>
        <h1 className={styles.title}>{thread.subject || t('threads.noSubject')}</h1>
        <div className={styles.badges}>
          <CategoryTag
            code={thread.category}
            name={categoryName(thread.category, thread.category_name)}
            pending={thread.pending}
          />
          <PriorityBadge priority={thread.priority} />
          <StatusBadge status={thread.status} />
          {thread.license && <LicenseTag info={thread.license} />}
          {thread.needs_review && (
            <span className={styles.reviewTag}>{t('threads.needsReview')}</span>
          )}
          {!thread.needs_review && thread.quality_sample && (
            <span className={styles.reviewTag}>{t('review.views.quality')}</span>
          )}
        </div>
        <p className={styles.meta}>
          <CustomerTag assignment={thread.assignment} />
          <span className={styles.metaDot} aria-hidden="true" />
          <span>{thread.customer ?? t('threads.unknownCustomer')}</span>
          <span className={styles.metaDot} aria-hidden="true" />
          <span>{t('threads.messageCount', { count: thread.message_count })}</span>
          <span className={styles.metaDot} aria-hidden="true" />
          <GroupTags groups={thread.groups} max={3} />
        </p>
      </header>

      <div className={styles.layout}>
        <div className={styles.main}>
          <SummaryCard thread={thread} onAnnotate={onAnnotate} />
          {thread.license && (
            <LicensePanel
              key={thread.license.message_id}
              threadId={thread.id}
              info={thread.license}
              focusReview={requested.license}
            />
          )}

          <AnnotationsPanel thread={thread} annotations={annotations} index={1} />

          <Panel index={2} className={styles.messages} aria-labelledby="thread-messages">
            <PanelHeader
              id="thread-messages"
              title={
                <span className={styles.messagesTitle}>
                  <MessagesSquare size={16} aria-hidden="true" />
                  {t('threadDetail.messages.title', { count: thread.messages.length })}
                </span>
              }
              subtitle={t('threadDetail.messages.subtitle')}
              extra={
                <div className={styles.messageTools}>
                  <Segmented<BodyMode>
                    size="small"
                    value={mode}
                    onChange={changeMode}
                    options={BODY_MODES.map((value) => ({
                      value,
                      label: t(`threadDetail.body.modes.${value}`),
                    }))}
                    aria-label={t('threadDetail.body.view')}
                  />
                  <Button
                    size="small"
                    type="text"
                    icon={allOpen ? <ChevronsDownUp size={14} /> : <ChevronsUpDown size={14} />}
                    onClick={() =>
                      setOpen(allOpen ? new Set() : new Set(thread.messages.map((m) => m.id)))
                    }
                  >
                    {allOpen
                      ? t('threadDetail.messages.collapse')
                      : t('threadDetail.messages.expand')}
                  </Button>
                  <Button
                    size="small"
                    icon={<Forward size={14} />}
                    onClick={() => setForwarding({ messageId: null })}
                  >
                    {t('forwarding.forwardThread')}
                  </Button>
                </div>
              }
            />
            <ol className={styles.timeline}>
              {thread.messages.map((message) => (
                <li key={message.id}>
                  <MessageCard
                    message={message}
                    mode={mode}
                    expanded={open.has(message.id)}
                    onToggle={() => toggle(message.id)}
                    onAnnotate={onAnnotate}
                    onForward={() => setForwarding({ messageId: message.id })}
                  />
                </li>
              ))}
            </ol>
          </Panel>
          <ForwardsPanel threadId={thread.id} index={3} />
        </div>

        <DetailSidebar thread={thread} onAnnotate={onAnnotate} />
      </div>

      <AnnotateDialog
        thread={thread}
        target={editing}
        replaces={active.find(
          (item) =>
            item.created_by_id === me?.id &&
            item.field === editing?.field &&
            item.message_id === editingMessage,
        )}
        confirmed={active.filter((item) => item.confirmation_status === 'confirmed').length}
        onClose={() => setEditing(null)}
      />
      {forwarding && (
        <ForwardDialog
          threadId={thread.id}
          messageId={forwarding.messageId}
          onClose={() => setForwarding(undefined)}
        />
      )}
    </>
  );
}

function DetailSkeleton() {
  const { t } = useTranslation();
  return (
    <div className={styles.skeleton} role="status" aria-label={t('threadDetail.loading')}>
      <span className={styles.block} data-size="title" />
      <div className={styles.layout}>
        <div className={styles.main}>
          <span className={styles.block} data-size="summary" />
          <span className={styles.block} data-size="messages" />
        </div>
        <div className={styles.main}>
          <span className={styles.block} data-size="side" />
          <span className={styles.block} data-size="side" />
        </div>
      </div>
    </div>
  );
}
