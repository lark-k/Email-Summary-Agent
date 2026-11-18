import { Select } from 'antd';
import { Building2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { useCustomers } from '@/api/customers';
import type { CustomerFilter } from '@/api/overview';
import { UNASSIGNED } from '@/api/overview';

const ALL = 0;

interface CustomerSelectProps {
  value: CustomerFilter | undefined;
  onChange: (customer: CustomerFilter | undefined) => void;
  className?: string;
  iconClassName?: string;
}

/** All customers, one customer with all its domains, or the threads without a customer. */
export function CustomerSelect({ value, onChange, className, iconClassName }: CustomerSelectProps) {
  const { t } = useTranslation();
  const customers = useCustomers();
  return (
    <Select<CustomerFilter>
      className={className}
      value={value ?? ALL}
      options={[
        { value: ALL, label: t('customers.filter.all') },
        ...(customers.data ?? []).map((customer) => ({
          value: customer.id,
          label: customer.name,
        })),
        { value: UNASSIGNED, label: t('customers.unassigned') },
      ]}
      onChange={(customer) => onChange(customer === ALL ? undefined : customer)}
      loading={customers.isPending}
      showSearch={{ optionFilterProp: 'label' }}
      prefix={<Building2 size={15} className={iconClassName} aria-hidden="true" />}
      aria-label={t('customers.filter.label')}
      popupMatchSelectWidth={false}
    />
  );
}
