import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';

import { useMe, useSaveLanguage } from '@/api/session';

import { DEFAULT_LANGUAGE, isLanguage, storeLanguage } from './index';
import type { Language } from './index';

/** The active language; components using it re-render when it changes. */
export function useCurrentLanguage(): Language {
  const { i18n } = useTranslation();
  return isLanguage(i18n.language) ? i18n.language : DEFAULT_LANGUAGE;
}

/**
 * The console language and a way to change it. A change applies at once, is kept on this
 * browser, and is saved to the profile when someone is signed in.
 */
export function useLanguage() {
  const { i18n } = useTranslation();
  const { data: me } = useMe();
  const save = useSaveLanguage();
  const language = useCurrentLanguage();

  const change = (next: Language) => {
    if (next === language) return;
    void i18n.changeLanguage(next);
    storeLanguage(next);
    if (me && me.language !== next) save.mutate(next);
  };

  return { language, change };
}

/**
 * Applies the profile language when a profile loads, so the choice follows the user across
 * browsers. It reacts to profile changes only: a switch made here waits for its save.
 */
export function useProfileLanguage() {
  const { i18n } = useTranslation();
  const { data: me } = useMe();
  const profileLanguage = me?.language;

  useEffect(() => {
    if (!isLanguage(profileLanguage) || profileLanguage === i18n.language) return;
    void i18n.changeLanguage(profileLanguage);
    storeLanguage(profileLanguage);
  }, [profileLanguage, i18n]);
}
