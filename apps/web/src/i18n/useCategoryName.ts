import { useCategories } from '@/api/settings';
import { useCurrentLanguage } from '@/i18n/useLanguage';

/** Keep the assigned category and model candidates in the same language. */
export function useCategoryName() {
  const language = useCurrentLanguage();
  const { data: categories } = useCategories();
  return (code: string, fallback?: string) => {
    const category = categories?.find((item) => item.code === code);
    return (language === 'zh-CN' && category?.name_zh) || category?.name || fallback || code;
  };
}
