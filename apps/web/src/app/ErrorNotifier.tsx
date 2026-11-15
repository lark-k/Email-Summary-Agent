import { useEffect } from 'react';

import type { ErrorReporter } from '@/api/queryClient';

import { useReportError } from './useReportError';

interface ErrorNotifierProps {
  register: (report: ErrorReporter | undefined) => void;
}

/** Shows failed requests as notifications; renders nothing. */
export function ErrorNotifier({ register }: ErrorNotifierProps) {
  const report = useReportError();

  useEffect(() => {
    register(report);
    return () => register(undefined);
  }, [register, report]);

  return null;
}
