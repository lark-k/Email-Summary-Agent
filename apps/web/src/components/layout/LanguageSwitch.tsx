import { Segmented } from 'antd';
import { useTranslation } from 'react-i18next';

import { LANGUAGES, isLanguage } from '@/i18n';
import { useLanguage } from '@/i18n/useLanguage';

import styles from './LanguageSwitch.module.css';

export function LanguageSwitch() {
  const { t } = useTranslation();
  const { language, change } = useLanguage();

  return (
    <Segmented
      className={styles.switch}
      size="small"
      value={language}
      onChange={(value) => isLanguage(value) && change(value)}
      options={LANGUAGES.map((value) => ({
        value,
        label: <span lang={value}>{t(`language.${value}`)}</span>,
      }))}
      aria-label={t('language.label')}
    />
  );
}
