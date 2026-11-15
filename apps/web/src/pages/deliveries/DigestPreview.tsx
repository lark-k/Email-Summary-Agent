import { Button, Drawer, Segmented, Skeleton } from 'antd';
import dayjs from 'dayjs';
import { CloudOff, FileText, Globe } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useDigestIssue } from '@/api/digests';
import { describeError } from '@/app/errorMessage';
import { StatusScreen } from '@/components/StatusScreen';

import styles from './DeliveriesPage.module.css';
import { DigestStatusTag } from './DeliveryParts';

type View = 'html' | 'text';

interface DigestPreviewProps {
  /** The digest to show; the drawer is closed without one. */
  id: number | undefined;
  onClose: () => void;
}

/** The email of an issued digest exactly as it was sent. */
export function DigestPreview({ id, onClose }: DigestPreviewProps) {
  const { t } = useTranslation();
  const issue = useDigestIssue(id);
  const [view, setView] = useState<View>('html');
  const data = issue.data;
  const when = (value: string | null) =>
    value ? dayjs(value).format(t('threads.formats.dateTime')) : '–';
  const shown: View = data && !data.body_html ? 'text' : view;

  return (
    <Drawer
      open={id !== undefined}
      onClose={onClose}
      size={760}
      title={data?.subject ?? t('deliveries.preview.title')}
      destroyOnHidden
      afterOpenChange={(open) => !open && setView('html')}
    >
      {data ? (
        <div className={styles.preview}>
          <dl className={styles.facts}>
            <div>
              <dt>{t('deliveries.columns.rule')}</dt>
              <dd>{data.rule.name}</dd>
            </div>
            <div>
              <dt>{t('deliveries.columns.status')}</dt>
              <dd>
                <DigestStatusTag status={data.status} />
              </dd>
            </div>
            <div>
              <dt>{t('deliveries.columns.revision')}</dt>
              <dd>{t('deliveries.revision', { revision: data.revision })}</dd>
            </div>
            <div>
              <dt>{t('deliveries.preview.language')}</dt>
              <dd>{t(`digestLanguages.${data.language}`)}</dd>
            </div>
            <div>
              <dt>{t('deliveries.preview.finalized')}</dt>
              <dd>{when(data.finalized_at)}</dd>
            </div>
            <div>
              <dt>{t('deliveries.columns.sent')}</dt>
              <dd>{when(data.sent_at)}</dd>
            </div>
            {data.effective_config_hash && (
              <div>
                <dt>{t('deliveries.preview.config')}</dt>
                <dd>
                  <code className={styles.mono}>{data.effective_config_hash.slice(0, 12)}</code>
                </dd>
              </div>
            )}
          </dl>

          {data.body_html || data.body_text ? (
            <>
              <Segmented<View>
                value={shown}
                onChange={setView}
                options={[
                  {
                    value: 'html',
                    label: t('deliveries.preview.html'),
                    icon: <Globe size={14} />,
                    disabled: !data.body_html,
                  },
                  {
                    value: 'text',
                    label: t('deliveries.preview.text'),
                    icon: <FileText size={14} />,
                    disabled: !data.body_text,
                  },
                ]}
                aria-label={t('deliveries.preview.view')}
              />
              {shown === 'html' ? (
                <iframe
                  className={styles.frame}
                  title={t('deliveries.preview.frame')}
                  sandbox=""
                  srcDoc={data.body_html ?? ''}
                />
              ) : (
                <pre className={styles.text}>{data.body_text}</pre>
              )}
            </>
          ) : (
            <p className={styles.noBody}>{t('deliveries.preview.noBody')}</p>
          )}
        </div>
      ) : issue.error ? (
        <StatusScreen
          icon={CloudOff}
          tone="danger"
          title={t('deliveries.preview.error')}
          description={describeError(issue.error, t)}
          actions={
            <Button type="primary" onClick={() => void issue.refetch()}>
              {t('list.retry')}
            </Button>
          }
        />
      ) : (
        <Skeleton active paragraph={{ rows: 10 }} />
      )}
    </Drawer>
  );
}
