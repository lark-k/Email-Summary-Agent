import type { LucideIcon } from 'lucide-react';
import { BadgeCheck, GitCompareArrows, Lightbulb } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';

import { PageHeader } from '@/components/PageHeader';
import layout from '@/pages/settings/SettingsPage.module.css';

import { ChangesSection } from './ChangesSection';
import { ConfirmationsSection } from './ConfirmationsSection';
import type { OptimizationSection } from './optimizationState';
import { OPTIMIZATION_SECTIONS, readSection, sectionSearch } from './optimizationState';
import { SuggestionsSection } from './SuggestionsSection';

const ICONS: Record<OptimizationSection, LucideIcon> = {
  confirmations: BadgeCheck,
  suggestions: Lightbulb,
  changes: GitCompareArrows,
};

/** Where corrections turn into global changes; the section is kept in the URL. */
export function OptimizationPage() {
  const { t } = useTranslation();
  const [search] = useSearchParams();
  const section = readSection(search);
  return (
    <>
      <PageHeader
        title={t('pages.optimization.title')}
        description={t('pages.optimization.description')}
      />
      <div className={layout.layout}>
        <nav className={layout.nav} aria-label={t('optimization.nav')}>
          {OPTIMIZATION_SECTIONS.map((key) => {
            const Icon = ICONS[key];
            return (
              <Link
                key={key}
                to={{ search: sectionSearch(key) }}
                replace
                className={layout.navItem}
                aria-current={key === section ? 'page' : undefined}
              >
                <span className={layout.navIcon} aria-hidden="true">
                  <Icon size={16} />
                </span>
                <span className={layout.navText}>
                  <strong>{t(`optimization.sections.${key}.title`)}</strong>
                  <span>{t(`optimization.sections.${key}.hint`)}</span>
                </span>
              </Link>
            );
          })}
        </nav>
        <div className={layout.content} key={section}>
          {section === 'confirmations' && <ConfirmationsSection />}
          {section === 'suggestions' && <SuggestionsSection />}
          {section === 'changes' && <ChangesSection />}
        </div>
      </div>
    </>
  );
}
