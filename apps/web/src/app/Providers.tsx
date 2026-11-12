import type { QueryClient } from '@tanstack/react-query';
import { QueryClientProvider } from '@tanstack/react-query';
import { App as AntApp, ConfigProvider } from 'antd';
import type { ConfigProviderProps } from 'antd';
import enUS from 'antd/locale/en_US';
import zhCN from 'antd/locale/zh_CN';
import type { ReactNode } from 'react';

import type { Language } from '@/i18n';
import { useCurrentLanguage, useProfileLanguage } from '@/i18n/useLanguage';

import { theme } from './theme';

const ANTD_LOCALES: Record<Language, ConfigProviderProps['locale']> = { en: enUS, 'zh-CN': zhCN };

interface ProvidersProps {
  queryClient: QueryClient;
  children: ReactNode;
}

/** Theme, Ant Design locale and data fetching for the whole console. */
export function Providers({ queryClient, children }: ProvidersProps) {
  return (
    <QueryClientProvider client={queryClient}>
      <Localized>{children}</Localized>
    </QueryClientProvider>
  );
}

function Localized({ children }: { children: ReactNode }) {
  const language = useCurrentLanguage();
  useProfileLanguage();
  return (
    <ConfigProvider theme={theme} locale={ANTD_LOCALES[language]}>
      <AntApp>{children}</AntApp>
    </ConfigProvider>
  );
}
