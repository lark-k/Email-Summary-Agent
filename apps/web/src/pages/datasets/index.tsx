import { Button, Drawer, Spin } from 'antd';
import { ChartColumn } from 'lucide-react';
import { lazy, Suspense, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { BusinessLine } from '@/api/annotations';

const Conversations = lazy(() => import('./DatasetsPage'));
const DatasetStats = lazy(() => import('./DatasetStats'));

export function DatasetStatsButton({ line }: { line?: BusinessLine }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        type={line ? 'primary' : 'default'}
        icon={<ChartColumn size={16} />}
        onClick={() => setOpen(true)}
      >
        {t(line ? 'datasets.statsByCategory' : 'datasets.stats')}
      </Button>
      <Drawer
        size={1080}
        title={t('datasets.stats')}
        open={open}
        onClose={() => setOpen(false)}
        destroyOnHidden
      >
        <Suspense fallback={<Spin />}>
          <DatasetStats initialLine={line ?? 'platform'} onSelect={() => setOpen(false)} />
        </Suspense>
      </Drawer>
    </>
  );
}

export function DatasetsPage() {
  return (
    <Suspense fallback={<Spin />}>
      <Conversations />
    </Suspense>
  );
}
