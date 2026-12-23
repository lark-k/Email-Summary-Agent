import { Button, Modal } from 'antd';
import dayjs from 'dayjs';
import { ArrowUpRight, ChartNoAxesColumn, ChevronDown, ChevronUp, Maximize2 } from 'lucide-react';
import { useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type {
  BusinessLine,
  LabelConversation,
  LabelPrediction,
  ReviewStatus,
} from '@/api/annotations';
import type { LicenseIntent } from '@/api/threads';

import { Status } from './LabelForm';
import styles from './LabelingPage.module.css';

function Messages({ messages }: Pick<LabelConversation, 'messages'>) {
  const { t } = useTranslation();
  if (!messages.length) return <p>{t('labeling.noBody')}</p>;
  return messages.map((mail) => (
    <article key={mail.id}>
      <div className={styles.meta}>
        <strong>
          {mail.from_name ||
            (mail.sender_kind
              ? t(`senderKinds.${mail.sender_kind}`)
              : t('threadDetail.unknownSender'))}
        </strong>
        <time dateTime={mail.internal_date}>
          {dayjs(mail.internal_date).format(t('threads.formats.dateTime'))}
        </time>
      </div>
      <p>{mail.cleaned_body || t('labeling.noBody')}</p>
    </article>
  ));
}

const lines = ['platform', 'license'] as const;

interface ModelProps {
  predictions: LabelConversation['predictions'];
  category: (code: string) => string;
}

function ModelResults({
  predictions,
  category,
  initialOpen,
}: ModelProps & { initialOpen: boolean }) {
  const { t, i18n } = useTranslation();
  const [show, setShow] = useState(false);
  const [open, setOpen] = useState(initialOpen);
  const name = (line: BusinessLine, code: string) =>
    line === 'license' ? t(`routing.intent.${code as LicenseIntent}`) : category(code);
  const format = (model: LabelPrediction, score: number) =>
    model.unit === 'decision'
      ? score.toLocaleString(i18n.language, { maximumFractionDigits: 4 })
      : score.toLocaleString(i18n.language, { style: 'percent', maximumFractionDigits: 1 });
  const available = lines.some((line) => Object.keys(predictions[line]?.scores ?? {}).length);
  return (
    <section className={styles.models} aria-label={t('labeling.models')}>
      <button
        type="button"
        className={styles.modelHeading}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <ChartNoAxesColumn size={16} aria-hidden />
        {t('labeling.models')}
        {open ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
      </button>
      {!open && <span className={styles.modelHint}>{t('labeling.hiddenModels')}</span>}
      {open &&
        lines.map((line) => {
          const model = predictions[line];
          const score = model?.scores[model.code];
          return (
            <div key={line} className={styles.model}>
              <span>{t(`assignments.${line}`)}</span>
              {model ? (
                <>
                  <strong>{name(line, model.code)}</strong>
                  <span>
                    {score == null
                      ? t('labeling.noScore')
                      : t(`labeling.${model.unit}`, { value: format(model, score) })}
                  </span>
                </>
              ) : (
                <span>{t('labeling.noModel')}</span>
              )}
            </div>
          );
        })}
      {open && available && (
        <Button type="link" size="small" onClick={() => setShow(true)}>
          {t('labeling.allScores')}
        </Button>
      )}
      <Modal
        open={show}
        destroyOnHidden
        title={t('labeling.allScores')}
        width={720}
        footer={null}
        onCancel={() => setShow(false)}
      >
        <p className={styles.scoreHelp}>{t('labeling.scoreHelp')}</p>
        <div className={styles.scoreLists}>
          {lines.map((line) => {
            const model = predictions[line];
            const scores = Object.entries(model?.scores ?? {}).sort((a, b) => b[1] - a[1]);
            return (
              <section key={line}>
                <h3>{t(`assignments.${line}`)}</h3>
                {!model ? (
                  t('labeling.noModel')
                ) : !scores.length ? (
                  t('labeling.noScore')
                ) : (
                  <dl>
                    {scores.map(([code, score]) => (
                      <div key={code} data-predicted={code === model.code}>
                        <dt>{name(line, code)}</dt>
                        <dd>{format(model, score)}</dd>
                      </div>
                    ))}
                  </dl>
                )}
              </section>
            );
          })}
        </div>
      </Modal>
    </section>
  );
}

interface ConversationProps {
  conversation: LabelConversation;
  status: ReviewStatus;
  children: ReactNode;
  steps: ReactNode;
  category: (code: string) => string;
  threadId?: number;
  batch?: string;
}

export function Conversation({
  conversation,
  category,
  threadId,
  batch,
  status,
  steps,
  children,
}: ConversationProps) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);
  const mail = useRef<HTMLDivElement>(null);
  const { subject, messages, predictions } = conversation;
  const title = subject || t('threads.noSubject');
  return (
    <>
      <section aria-labelledby="mail-subject" className={styles.reading}>
        <header className={styles.messageBar}>
          <div className={styles.messageInfo}>
            <Status status={status} />
            {batch && (
              <span className={styles.batch} title={batch}>
                {batch}
              </span>
            )}
            <span>{t('labeling.messages', { total: messages.length })}</span>
          </div>
          <div className={styles.tools}>
            {messages.length > 1 && (
              <Button
                type="text"
                size="small"
                onClick={() => {
                  const box = mail.current;
                  const last = box?.lastElementChild;
                  if (box && last instanceof HTMLElement) {
                    box.scrollTop = last.offsetTop;
                    box.focus({ preventScroll: true });
                  }
                }}
              >
                {t('labeling.latest')}
              </Button>
            )}
            {!!messages.length && (
              <Button
                type="text"
                size="small"
                icon={<Maximize2 size={14} />}
                onClick={() => setExpanded(true)}
              >
                {t('labeling.expand')}
              </Button>
            )}
            {threadId && (
              <Link to={`/threads/${threadId}`} target="_blank" rel="noopener noreferrer">
                {t('labeling.viewThread')}
                <ArrowUpRight size={14} aria-hidden />
              </Link>
            )}
          </div>
          {steps}
        </header>
        <div ref={mail} className={styles.mail} tabIndex={0}>
          <h2 id="mail-subject">{title}</h2>
          <Messages messages={messages} />
        </div>
        <Modal
          title={<span className={styles.subject}>{title}</span>}
          width={920}
          open={expanded}
          destroyOnHidden
          footer={null}
          onCancel={() => setExpanded(false)}
        >
          <div className={styles.fullMail} tabIndex={0}>
            <Messages messages={messages} />
          </div>
        </Modal>
      </section>
      <ModelResults
        predictions={predictions}
        category={category}
        initialOpen={status !== 'unlabeled'}
      />
      <div className={styles.annotations}>{children}</div>
    </>
  );
}
