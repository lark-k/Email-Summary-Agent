import { useMemo } from 'react';

import { useCurrentLanguage } from './useLanguage';

/** Number and percent formatting in the console language. */
export function useFormat() {
  const language = useCurrentLanguage();
  return useMemo(() => {
    const number = new Intl.NumberFormat(language);
    const percent = new Intl.NumberFormat(language, { style: 'percent', maximumFractionDigits: 0 });
    return {
      number: (value: number) => number.format(value),
      percent: (ratio: number) => percent.format(ratio),
    };
  }, [language]);
}
