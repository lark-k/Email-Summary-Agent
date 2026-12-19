import { useTranslation } from 'react-i18next';

import type { AnnotationField } from '@/api/annotations';
import { useGroups } from '@/api/settings';
import { useCategoryName } from '@/i18n/useCategoryName';

/** How an annotated value reads in the console; null and empty values read as "none". */
export function useValueLabel() {
  const { t } = useTranslation();
  // Archived categories too, so older annotations keep their names.
  const categoryName = useCategoryName();
  const groups = useGroups();

  return (field: AnnotationField, value: unknown): string => {
    if (value === null || value === undefined || value === '') {
      return field === 'exclusion' ? t('annotations.values.kept') : t('annotations.values.none');
    }
    switch (field) {
      case 'category':
        return categoryName(String(value));
      case 'priority':
        return t(`priorities.${value as 'high' | 'medium' | 'low'}`);
      case 'sender_kind':
        return t(`senderKinds.${value as 'customer' | 'internal'}`);
      case 'exclusion':
        return t(`exclusionKinds.${value as 'marketing' | 'system_notification'}`);
      case 'needs_reply':
      case 'is_marketing':
        return t(value ? 'threadDetail.model.yes' : 'threadDetail.model.no');
      case 'group_ids': {
        const ids = value as number[];
        if (ids.length === 0) return t('annotations.values.noGroups');
        return ids
          .map((id) => groups.data?.find((group) => group.id === id)?.name ?? `#${id}`)
          .join(t('threadDetail.listSeparator'));
      }
      default:
        return String(value);
    }
  };
}
