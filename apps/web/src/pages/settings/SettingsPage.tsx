import type { LucideIcon } from 'lucide-react';
import {
  Building2,
  Flag,
  Mails,
  Route,
  ShieldBan,
  ShieldCheck,
  SlidersHorizontal,
  Tags,
  UserRoundCog,
  Users,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';

import { PageHeader } from '@/components/PageHeader';

import { CategoriesSection } from './CategoriesSection';
import { ClassificationSection } from './ClassificationSection';
import { CustomersSection } from './CustomersSection';
import { FiltersSection } from './FiltersSection';
import { GeneralSection } from './GeneralSection';
import { GroupsSection } from './GroupsSection';
import { PrioritiesSection } from './PrioritiesSection';
import { RecipientRulesSection } from './RecipientRulesSection';
import { ScopesSection } from './ScopesSection';
import { ConfigBanner } from './SettingsParts';
import styles from './SettingsPage.module.css';
import type { SettingsSection } from './settingsState';
import { readSection, sectionSearch, SETTINGS_SECTIONS } from './settingsState';
import { UsersSection } from './UsersSection';

const ICONS: Record<SettingsSection, LucideIcon> = {
  general: SlidersHorizontal,
  scopes: ShieldCheck,
  users: UserRoundCog,
  groups: Users,
  customers: Building2,
  categories: Tags,
  classification: Route,
  priorities: Flag,
  recipients: Mails,
  filters: ShieldBan,
};

/** Console settings, one section at a time; the section is kept in the URL. */
export function SettingsPage() {
  const { t } = useTranslation();
  const [search] = useSearchParams();
  const section = readSection(search);
  return (
    <>
      <PageHeader title={t('pages.settings.title')} description={t('pages.settings.description')} />
      <ConfigBanner />
      <div className={styles.layout}>
        <nav className={styles.nav} aria-label={t('settings.nav')}>
          {SETTINGS_SECTIONS.map((key) => {
            const Icon = ICONS[key];
            const current = key === section;
            return (
              <Link
                key={key}
                to={{ search: sectionSearch(key) }}
                replace
                className={styles.navItem}
                aria-current={current ? 'page' : undefined}
              >
                <span className={styles.navIcon} aria-hidden="true">
                  <Icon size={16} />
                </span>
                <span className={styles.navText}>
                  <strong>{t(`settings.sections.${key}.title`)}</strong>
                  <span>{t(`settings.sections.${key}.hint`)}</span>
                </span>
              </Link>
            );
          })}
        </nav>
        <div className={styles.content} key={section}>
          {section === 'general' && <GeneralSection />}
          {section === 'scopes' && <ScopesSection />}
          {section === 'users' && <UsersSection />}
          {section === 'groups' && <GroupsSection />}
          {section === 'customers' && <CustomersSection />}
          {section === 'categories' && <CategoriesSection />}
          {section === 'classification' && <ClassificationSection />}
          {section === 'priorities' && <PrioritiesSection />}
          {section === 'recipients' && <RecipientRulesSection />}
          {section === 'filters' && <FiltersSection />}
        </div>
      </div>
    </>
  );
}
