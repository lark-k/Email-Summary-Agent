import dayjs from 'dayjs';
import { describe, expect, it } from 'vitest';

import {
  ceilingOf,
  confusionLabels,
  isProposalField,
  lastWeek,
  linePath,
  parseReason,
  progressOf,
  recallLabels,
  trendOf,
  xAt,
  yAt,
} from './improvementState';
import type { Plot } from './improvementState';

const PLOT: Plot = { width: 120, height: 60, pad: { top: 10, right: 10, bottom: 10, left: 10 } };

describe('gate reasons', () => {
  it('names the category of a recall drop and leaves unknown codes out', () => {
    expect(parseReason('recall_drop:quote_new')).toEqual({
      key: 'recall_drop',
      category: 'quote_new',
    });
    expect(parseReason('insufficient_cases')).toEqual({
      key: 'insufficient_cases',
      category: undefined,
    });
    expect(parseReason('something_new').key).toBeNull();
  });
});

describe('score trends', () => {
  it('compares in the direction that is better for the measure', () => {
    expect(trendOf(0.8, 0.85)).toBe('better');
    expect(trendOf(0.8, 0.75)).toBe('worse');
    expect(trendOf(0.05, 0.1, true)).toBe('worse');
    expect(trendOf(0.05, 0, true)).toBe('better');
    expect(trendOf(0.8, 0.80001)).toBe('same');
    expect(trendOf(null, 0.8)).toBeNull();
    expect(trendOf(0.8, undefined)).toBeNull();
  });
});

describe('category labels', () => {
  it('collects expected and predicted categories of the matrix', () => {
    expect(
      confusionLabels({ confusion: { quote_new: { demo: 1, quote_new: 2 }, inquiry: {} } }),
    ).toEqual(['demo', 'inquiry', 'quote_new']);
  });

  it('merges the recall categories of both runs', () => {
    expect(recallLabels({ recall: { demo: 1 } }, null, { recall: { inquiry: 0.5 } })).toEqual([
      'demo',
      'inquiry',
    ]);
  });

  it('knows the fields a reprocess compares', () => {
    expect(isProposalField('summary_zh')).toBe(true);
    expect(isProposalField('priority')).toBe(false);
  });
});

describe('job progress', () => {
  it('is the share of the estimate, complete once the run succeeds', () => {
    expect(progressOf({ status: 'running', processed_count: 3, estimated_count: 12 })).toBe(0.25);
    expect(progressOf({ status: 'running', processed_count: 0, estimated_count: 0 })).toBe(0);
    expect(progressOf({ status: 'succeeded', processed_count: 0, estimated_count: 0 })).toBe(1);
    expect(progressOf({ status: 'failed', processed_count: 20, estimated_count: 12 })).toBe(1);
  });
});

describe('default reprocess range', () => {
  it('covers the last seven days', () => {
    expect(lastWeek(dayjs('2026-11-17'))).toEqual({
      date_from: '2026-11-11',
      date_to: '2026-11-17',
    });
  });
});

describe('line chart', () => {
  it('picks the smallest ceiling that holds every value', () => {
    expect(ceilingOf([{ key: 'a', values: [0.01, null, 0.04] }])).toBe(0.05);
    expect(
      ceilingOf([
        { key: 'a', values: [0.12] },
        { key: 'b', values: [0.3] },
      ]),
    ).toBe(0.5);
    expect(ceilingOf([{ key: 'a', values: [null] }])).toBe(0.05);
    expect(ceilingOf([{ key: 'a', values: [2.4] }])).toBe(3);
  });

  it('spaces points evenly and centres a single one', () => {
    expect(xAt(PLOT, 0, 3)).toBe(10);
    expect(xAt(PLOT, 2, 3)).toBe(110);
    expect(xAt(PLOT, 0, 1)).toBe(60);
    expect(yAt(PLOT, 0, 1)).toBe(50);
    expect(yAt(PLOT, 1, 1)).toBe(10);
    expect(yAt(PLOT, 2, 1)).toBe(10);
  });

  it('breaks the line where a value is missing', () => {
    expect(linePath(PLOT, [0, 1, null, 0.5], 1)).toBe('M10.0 50.0 L43.3 10.0 M110.0 30.0');
    expect(linePath(PLOT, [null, null], 1)).toBe('');
  });
});
