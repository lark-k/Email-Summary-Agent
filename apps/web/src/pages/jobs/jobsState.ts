import type { JobName, JobRun, JobStatus } from '@/api/jobs';
import { JOB_NAMES, JOB_STATUSES } from '@/api/jobs';
import { oneOf, pageSizeOf, positive, writePaging } from '@/app/urlParams';

export interface JobListState {
  jobNames: JobName[];
  statuses: JobStatus[];
  page: number;
  pageSize: number;
}

export function readJobState(search: URLSearchParams): JobListState {
  return {
    jobNames: oneOf(search.getAll('job'), JOB_NAMES),
    statuses: oneOf(search.getAll('status'), JOB_STATUSES),
    page: positive(search.get('page')) ?? 1,
    pageSize: pageSizeOf(search.get('size')),
  };
}

export function writeJobState(state: JobListState): URLSearchParams {
  const search = new URLSearchParams();
  for (const name of state.jobNames) search.append('job', name);
  for (const s of state.statuses) search.append('status', s);
  writePaging(search, state.page, state.pageSize);
  return search;
}

export function activeJobFilters(state: JobListState): number {
  return [state.jobNames.length > 0, state.statuses.length > 0].filter(Boolean).length;
}

/** How long a run took, from its recorded duration or else its start and end. */
export function durationOf(run: JobRun): number | undefined {
  const recorded = run.details.duration_ms;
  if (typeof recorded === 'number') return recorded;
  if (!run.finished_at) return undefined;
  return new Date(run.finished_at).getTime() - new Date(run.started_at).getTime();
}

/** `850 ms`, `12.4 s`, `3 min 5 s`, `1 h 2 min`. */
export function formatDuration(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const seconds = ms / 1000;
  if (seconds < 60) return `${seconds < 10 ? seconds.toFixed(1) : Math.round(seconds)} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min ${Math.round(seconds % 60)} s`;
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

type Scalar = string | number | boolean | null;

export interface RunDetails {
  /** Counts and ids of the run as a whole. */
  facts: [string, Scalar][];
  /** Pipeline steps with their own counts, in the order they ran. */
  steps: { name: string; values: [string, Scalar][] }[];
}

const SHOWN_ELSEWHERE = new Set(['duration_ms', 'retryable']);

const isScalar = (value: unknown): value is Scalar =>
  value === null || ['string', 'number', 'boolean'].includes(typeof value);

/** The details of a run split into whole-run facts and per-step counts. */
export function splitDetails(details: Record<string, unknown>): RunDetails {
  const facts: RunDetails['facts'] = [];
  const steps: RunDetails['steps'] = [];
  for (const [key, value] of Object.entries(details)) {
    if (SHOWN_ELSEWHERE.has(key)) continue;
    if (isScalar(value)) facts.push([key, value]);
    else if (value && typeof value === 'object' && !Array.isArray(value)) {
      const values = Object.entries(value).map(([k, v]): [string, Scalar] => [
        k,
        isScalar(v) ? v : JSON.stringify(v),
      ]);
      steps.push({ name: key, values });
    } else facts.push([key, JSON.stringify(value)]);
  }
  return { facts, steps };
}
