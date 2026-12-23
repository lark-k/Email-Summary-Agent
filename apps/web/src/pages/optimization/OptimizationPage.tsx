import { Button } from 'antd';
import type { LucideIcon } from 'lucide-react';
import {
  BadgeCheck,
  FlaskConical,
  GitCompareArrows,
  Lightbulb,
  LineChart,
  RefreshCcw,
} from 'lucide-react';
import type { ComponentType } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useSearchParams } from 'react-router';

import { useIsAdmin } from '@/api/session';
import { PageHeader } from '@/components/PageHeader';
import { DatasetStatsButton } from '@/pages/datasets';
import { evaluationUrl } from '@/pages/datasets/datasetState';
import layout from '@/pages/settings/SettingsPage.module.css';

import { ChangesSection } from './ChangesSection';
import { ConfirmationsSection } from './ConfirmationsSection';
import { EvaluationSection } from './EvaluationSection';
import type { OptimizationSection } from './optimizationState';
import { OPTIMIZATION_SECTIONS, readSection, sectionSearch } from './optimizationState';
import styles from './OptimizationPage.module.css';
import { ReprocessSection } from './ReprocessSection';
import { SuggestionsSection } from './SuggestionsSection';
import { TrendSection } from './TrendSection';

const ICONS: Record<OptimizationSection, LucideIcon> = {
  confirmations: BadgeCheck,
  suggestions: Lightbulb,
  changes: GitCompareArrows,
  evaluation: FlaskConical,
  reprocess: RefreshCcw,
  trend: LineChart,
};

const SECTIONS: Record<OptimizationSection, ComponentType> = {
  confirmations: ConfirmationsSection,
  suggestions: SuggestionsSection,
  changes: ChangesSection,
  evaluation: EvaluationSection,
  reprocess: ReprocessSection,
  trend: TrendSection,
};

/** Where corrections turn into global changes; the section is kept in the URL. */
export function OptimizationPage() {
  const { t } = useTranslation();
  const [search] = useSearchParams();
  const admin = useIsAdmin();
  const navigate = useNavigate();
  const section = readSection(search);
  const Section = SECTIONS[section];
  return (
    <>
      <PageHeader
        title={t('pages.optimization.title')}
        description={t('pages.optimization.description')}
        extra={
          <>
            {admin && (
              <Button
                icon={<FlaskConical size={16} />}
                onClick={() => navigate(evaluationUrl('platform'))}
              >
                {t('modelEval.title')}
              </Button>
            )}
            <DatasetStatsButton />
          </>
        }
      />
      <div className={layout.layout}>
        <nav className={`${layout.nav} ${styles.sectionNav}`} aria-label={t('optimization.nav')}>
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
          <Section />
        </div>
      </div>
    </>
  );
}
