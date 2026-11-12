import { describe, expect, it } from 'vitest';

import { niceScale, parseDay, shiftDay, sparkline, todayIn } from './chart';

describe('parseDay', () => {
  it('accepts a real date', () => {
    expect(parseDay('2026-11-12')).toBe('2026-11-12');
    expect(parseDay('2028-02-29')).toBe('2028-02-29');
  });

  it.each([null, '', '2026-11-1', '2026/11/12', '2026-02-30', '2026-13-01', 'today'])(
    'rejects %s',
    (value) => {
      expect(parseDay(value)).toBeUndefined();
    },
  );
});

describe('shiftDay', () => {
  it('moves across month and year ends', () => {
    expect(shiftDay('2026-11-30', 1)).toBe('2026-12-01');
    expect(shiftDay('2027-01-01', -1)).toBe('2026-12-31');
  });
});

describe('todayIn', () => {
  it('uses the time zone, not the browser', () => {
    const lateUtc = new Date('2026-11-11T17:30:00Z');

    expect(todayIn('Asia/Shanghai', lateUtc)).toBe('2026-11-12');
    expect(todayIn('America/New_York', lateUtc)).toBe('2026-11-11');
  });
});

describe('niceScale', () => {
  it.each([
    [5, 6, [0, 2, 4, 6]],
    [8, 8, [0, 2, 4, 6, 8]],
    [13, 15, [0, 5, 10, 15]],
    [1, 1, [0, 1]],
    [37, 40, [0, 10, 20, 30, 40]],
    [180, 200, [0, 50, 100, 150, 200]],
  ])('fits a peak of %i under %i', (peak, max, ticks) => {
    expect(niceScale(peak)).toEqual({ max, ticks });
  });

  it('draws an axis without data', () => {
    expect(niceScale(0)).toEqual({ max: 4, ticks: [0, 1, 2, 3, 4] });
  });
});

describe('sparkline', () => {
  it('spans the box with the peak at the top inset', () => {
    const { line, area, last } = sparkline([0, 2, 1], 100, 20, 2);

    expect(line).toBe('M0.00 18.00 L50.00 2.00 L100.00 10.00');
    expect(area).toBe(`${line} L100.00 20 L0 20 Z`);
    expect(last).toEqual({ x: 100, y: 10 });
  });

  it('keeps a flat line at the bottom when every value is zero', () => {
    expect(sparkline([0, 0], 10, 10, 1).line).toBe('M0.00 9.00 L10.00 9.00');
  });
});
