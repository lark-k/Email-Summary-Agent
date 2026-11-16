import { useMemo } from 'react';

import { useCurrentLanguage } from './useLanguage';

/** Number and percent formatting in the console language. */
export function useFormat() {
  const language = useCurrentLanguage();
  return useMemo(() => {
    const number = new Intl.NumberFormat(language);
    const percent = new Intl.NumberFormat(language, { style: 'percent', maximumFractionDigits: 0 });
    const ratio = new Intl.NumberFormat(language, { style: 'percent', maximumFractionDigits: 1 });
    const score = new Intl.NumberFormat(language, {
      minimumFractionDigits: 3,
      maximumFractionDigits: 3,
    });
    return {
      number: (value: number) => number.format(value),
      percent: (value: number) => percent.format(value),
      /** A rate to one decimal, for measures that move by less than a percent. */
      ratio: (value: number) => ratio.format(value),
      /** A 0–1 score such as macro F1, to three places. */
      score: (value: number) => score.format(value),
    };
  }, [language]);
}
