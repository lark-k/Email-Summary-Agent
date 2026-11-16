import dayjs from 'dayjs';

import type { BatchJob } from '@/api/batchJobs';
import type { EvalRun } from '@/api/evaluations';
import type { DateRange } from '@/api/reprocess';
import en from '@/locales/en.json';

export type GateReasonKey = keyof typeof en.optimization.evaluation.reasons;

const isReasonKey = (key: string): key is GateReasonKey =>
  Object.hasOwn(en.optimization.evaluation.reasons, key);

/** A gate reason code; `recall_drop:<category>` names the category that dropped. */
export function parseReason(code: string): { key: GateReasonKey | null; category?: string } {
  const [key = '', category] = code.split(':', 2);
  return { key: isReasonKey(key) ? key : null, category };
}

export type ProposalField = keyof typeof en.optimization.reprocess.fields;

export const isProposalField = (field: string): field is ProposalField =>
  Object.hasOwn(en.optimization.reprocess.fields, field);

export type ScoreKey = 'macro_f1' | 'ad_false_kill_rate' | 'parsing_pass_rate';

/** Scores of the comparison table; for the false-kill rate lower is better. */
export const SCORES: readonly { key: ScoreKey; lowerIsBetter: boolean }[] = [
  { key: 'macro_f1', lowerIsBetter: false },
  { key: 'ad_false_kill_rate', lowerIsBetter: true },
  { key: 'parsing_pass_rate', lowerIsBetter: false },
];

export type Trend = 'better' | 'worse' | 'same' | null;

/** How the candidate moved from the baseline; null when either is unknown. */
export function trendOf(
  baseline: number | null | undefined,
  proposed: number | null | undefined,
  lowerIsBetter = false,
): Trend {
  if (baseline === null || baseline === undefined) return null;
  if (proposed === null || proposed === undefined) return null;
  const change = Math.round((proposed - baseline) * 10_000);
  if (change === 0) return 'same';
  return change > 0 !== lowerIsBetter ? 'better' : 'worse';
}

/** Every category that is expected or predicted in a run, sorted. */
export function confusionLabels(run: Pick<EvalRun, 'confusion'>): string[] {
  const labels = new Set<string>();
  for (const [expected, row] of Object.entries(run.confusion)) {
    labels.add(expected);
    for (const predicted of Object.keys(row)) labels.add(predicted);
  }
  return [...labels].sort();
}

/** Categories of either run's recall, sorted. */
export function recallLabels(...runs: (Pick<EvalRun, 'recall'> | null)[]): string[] {
  return [...new Set(runs.flatMap((run) => Object.keys(run?.recall ?? {})))].sort();
}

/** Share of the estimate done; a finished run is complete. */
export function progressOf(job: Pick<BatchJob, 'status' | 'processed_count' | 'estimated_count'>) {
  if (job.status === 'succeeded') return 1;
  if (job.estimated_count <= 0) return 0;
  return Math.min(1, job.processed_count / job.estimated_count);
}

/** The last seven local days, today included. */
export function lastWeek(today = dayjs()): DateRange {
  return {
    date_from: today.subtract(6, 'day').format('YYYY-MM-DD'),
    date_to: today.format('YYYY-MM-DD'),
  };
}

export interface Series {
  key: string;
  values: (number | null)[];
}

/** The smallest of 0.05, 0.1, 0.2, 0.5 and 1 that holds every value; rates stay below 1. */
export function ceilingOf(series: Series[]): number {
  const top = Math.max(0, ...series.flatMap((s) => s.values.filter((v) => v !== null)));
  return [0.05, 0.1, 0.2, 0.5, 1].find((step) => top <= step) ?? Math.ceil(top);
}

export interface Plot {
  width: number;
  height: number;
  /** Space around the drawing area for the axes. */
  pad: { top: number; right: number; bottom: number; left: number };
}

/** The x of the `index`th of `count` evenly spaced points. */
export function xAt(plot: Plot, index: number, count: number): number {
  const inner = plot.width - plot.pad.left - plot.pad.right;
  return plot.pad.left + (count <= 1 ? inner / 2 : (inner * index) / (count - 1));
}

export function yAt(plot: Plot, value: number, ceiling: number): number {
  const inner = plot.height - plot.pad.top - plot.pad.bottom;
  return plot.pad.top + inner * (1 - Math.min(value, ceiling) / ceiling);
}

/** An SVG path through the known values; a gap starts a new segment. */
export function linePath(plot: Plot, values: (number | null)[], ceiling: number): string {
  let path = '';
  let drawing = false;
  values.forEach((value, index) => {
    if (value === null) {
      drawing = false;
      return;
    }
    const x = xAt(plot, index, values.length).toFixed(1);
    const y = yAt(plot, value, ceiling).toFixed(1);
    path += `${drawing ? 'L' : 'M'}${x} ${y} `;
    drawing = true;
  });
  return path.trim();
}
