import { App, Select } from 'antd';
import { Sparkles, TriangleAlert, UserPlus } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { CustomerItem } from '@/api/customers';
import { useAssignThread, useCustomers } from '@/api/customers';
import { useIsAdmin } from '@/api/session';
import type { ThreadDetail } from '@/api/threads';
import { AdminButton } from '@/components/AdminButton';
import { Panel, PanelHeader } from '@/components/Panel';
import { CustomerTag } from '@/components/ThreadBadges';
import { addCustomerSearch } from '@/pages/settings/settingsState';

import styles from './ThreadDetailPage.module.css';

const NONE = 'none';

type How = 'manual' | 'manualNone' | 'email' | 'domain' | 'conflict' | 'none';

/** How the assignment came about, as a translation key under `threadDetail.customer.how`. */
function howOf(thread: ThreadDetail): How {
  const { assignment } = thread;
  if (assignment.conflict) return 'conflict';
  if (assignment.source === 'manual') return assignment.customer ? 'manual' : 'manualNone';
  return assignment.source ?? 'none';
}

/** The customer whose name the model gave, compared without case. */
function matchOf(suggestion: string | null, customers: CustomerItem[] | undefined) {
  const name = suggestion?.trim().toLowerCase();
  if (!name) return undefined;
  return customers?.find((customer) => customer.name.toLowerCase() === name);
}

/** The ruled customer of a thread, the model's suggestion, and an admin's manual choice. */
export function CustomerPanel({ thread, index }: { thread: ThreadDetail; index: number }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const admin = useIsAdmin();
  const customers = useCustomers();
  const assign = useAssignThread();
  const { assignment, suggestion } = thread;
  const current = assignment.customer?.id ?? null;
  const keyIds = new Set(customers.data?.filter((c) => c.key_customer).map((c) => c.id));
  const matched = matchOf(suggestion, customers.data);

  const choose = (customerId: number | null, name?: string) =>
    assign.mutateAsync({ threadId: thread.id, customerId }).then(
      () =>
        void message.success(
          name
            ? t('threadDetail.customer.assignedDone', { name })
            : t('threadDetail.customer.unassignedDone'),
        ),
      () => undefined,
    );

  return (
    <Panel index={index} aria-labelledby="thread-customer">
      <PanelHeader
        id="thread-customer"
        title={t('threadDetail.customer.title')}
        subtitle={t(`threadDetail.customer.how.${howOf(thread)}`)}
      />
      <div className={styles.customerNow}>
        <CustomerTag
          assignment={assignment}
          keyCustomer={current !== null && keyIds.has(current)}
        />
      </div>

      {assignment.conflict && (
        <div className={styles.customerConflict} role="note">
          <TriangleAlert size={14} aria-hidden="true" />
          <span>
            <strong>{t('threadDetail.customer.conflictTitle')}</strong>
            <span>{t('threadDetail.customer.conflictHint')}</span>
            <span className={styles.customerPicks}>
              {assignment.candidates.map((candidate) => (
                <AdminButton
                  key={candidate.id}
                  size="small"
                  loading={assign.isPending && assign.variables?.customerId === candidate.id}
                  onClick={() => void choose(candidate.id, candidate.name)}
                >
                  {t('threadDetail.customer.assignTo', { name: candidate.name })}
                </AdminButton>
              ))}
            </span>
          </span>
        </div>
      )}

      {suggestion && (
        <div className={styles.customerSuggestion}>
          <Sparkles size={14} aria-hidden="true" />
          <span>
            <span className={styles.customerSuggestionText}>
              {t('threadDetail.customer.suggestion')}
              <strong>{suggestion}</strong>
            </span>
            <span className={styles.customerSuggestionHint}>
              {matched
                ? matched.id === current
                  ? t('threadDetail.customer.suggestionSame')
                  : t('threadDetail.customer.suggestionMatch')
                : t('threadDetail.customer.suggestionUnknown')}
            </span>
            {matched && matched.id !== current && (
              <AdminButton
                size="small"
                className={styles.customerSuggestionAction}
                loading={assign.isPending && assign.variables?.customerId === matched.id}
                onClick={() => void choose(matched.id, matched.name)}
              >
                {t('threadDetail.customer.assignTo', { name: matched.name })}
              </AdminButton>
            )}
            {!matched && admin && customers.data && (
              <Link
                to={`/settings${addCustomerSearch(suggestion)}`}
                className={styles.customerSuggestionLink}
              >
                <UserPlus size={13} aria-hidden="true" />
                {t('threadDetail.customer.addSuggested', { name: suggestion })}
              </Link>
            )}
          </span>
        </div>
      )}

      {admin && (
        <ManualChoice
          key={`${current ?? NONE}-${assignment.source ?? NONE}`}
          current={current}
          manual={assignment.source === 'manual'}
          customers={customers.data ?? []}
          loading={customers.isPending}
          saving={assign.isPending}
          onSave={(id) => void choose(id, customers.data?.find((c) => c.id === id)?.name)}
        />
      )}
    </Panel>
  );
}

interface ManualChoiceProps {
  current: number | null;
  /** The current assignment is already an admin's choice. */
  manual: boolean;
  customers: CustomerItem[];
  loading: boolean;
  saving: boolean;
  onSave: (customerId: number | null) => void;
}

function ManualChoice({ current, manual, customers, loading, saving, onSave }: ManualChoiceProps) {
  const { t } = useTranslation();
  const [choice, setChoice] = useState<number | typeof NONE>(current ?? NONE);
  const chosen = choice === NONE ? null : choice;
  const unchanged = manual && chosen === current;
  return (
    <div className={styles.customerChoice}>
      <label htmlFor="thread-customer-choice" className={styles.customerChoiceLabel}>
        {t('threadDetail.customer.choose')}
      </label>
      <div className={styles.customerChoiceRow}>
        <Select<number | typeof NONE>
          id="thread-customer-choice"
          value={choice}
          onChange={setChoice}
          loading={loading}
          showSearch={{ optionFilterProp: 'label' }}
          className={styles.customerSelect}
          options={[
            { value: NONE, label: t('threadDetail.customer.leaveUnassigned') },
            ...customers.map((customer) => ({ value: customer.id, label: customer.name })),
          ]}
        />
        <AdminButton
          type="primary"
          disabled={unchanged}
          loading={saving}
          onClick={() => onSave(chosen)}
        >
          {t('threadDetail.customer.save')}
        </AdminButton>
      </div>
      <p className={styles.customerChoiceHint}>{t('threadDetail.customer.chooseHint')}</p>
    </div>
  );
}
