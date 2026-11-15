import en from '@/locales/en.json';

/** A guard for codes with a translation in `table`; codes the console does not know yet show as is. */
const known =
  <T extends object>(table: T) =>
  (code: string): code is Extract<keyof T, string> =>
    Object.hasOwn(table, code);

export const isFilterRule = known(en.filterRules);
export const isSignal = known(en.signals);
export const isReviewReason = known(en.reviewReasons);
export const isFieldName = known(en.fields);
