import { describe, expect, it } from 'vitest';

import { jobRun } from '@/test/digests';

import { durationOf, formatDuration, readJobState, splitDetails, writeJobState } from './jobsState';

describe('jobs state', () => {
  it('reads known jobs and statuses only', () => {
    const state = readJobState(
      new URLSearchParams('job=sync&job=reindex&job=send&status=failed&page=3'),
    );
    expect(state).toEqual({
      jobNames: ['sync', 'send'],
      statuses: ['failed'],
      page: 3,
      pageSize: 20,
    });
    expect(writeJobState(state).toString()).toBe('job=sync&job=send&status=failed&page=3');
  });

  it('formats durations for reading at a glance', () => {
    expect(formatDuration(850)).toBe('850 ms');
    expect(formatDuration(4_200)).toBe('4.2 s');
    expect(formatDuration(42_000)).toBe('42 s');
    expect(formatDuration(185_000)).toBe('3 min 5 s');
    expect(formatDuration(3_720_000)).toBe('1 h 2 min');
  });

  it('takes the recorded duration, or else the start and end', () => {
    expect(durationOf(jobRun())).toBe(12_400);
    expect(durationOf(jobRun({ details: {} }))).toBe(12_000);
    expect(durationOf(jobRun({ details: {}, finished_at: null }))).toBeUndefined();
  });

  it('splits the details into whole-run facts and steps', () => {
    expect(splitDetails(jobRun().details)).toEqual({
      facts: [['sync_run_id', 9]],
      steps: [
        {
          name: 'ingest',
          values: [
            ['processed', 12],
            ['duration_ms', 4200],
            ['skipped', 1],
          ],
        },
        {
          name: 'classify',
          values: [
            ['processed', 5],
            ['duration_ms', 7300],
          ],
        },
      ],
    });
    expect(splitDetails({ retryable: false, duration_ms: 3, ids: [1, 2] })).toEqual({
      facts: [['ids', '[1,2]']],
      steps: [],
    });
  });
});
