import dayjs from 'dayjs';

const DAY_FORMAT = 'YYYY-MM-DD';
const DAY_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

/** A `YYYY-MM-DD` that is a real date, or undefined. */
export function parseDay(value: string | null): string | undefined {
  if (!value || !DAY_PATTERN.test(value)) return undefined;
  // dayjs rolls 02-30 over to March, so a date that changes on the way back is not real.
  const day = dayjs(value);
  return day.isValid() && day.format(DAY_FORMAT) === value ? value : undefined;
}

export function shiftDay(day: string, days: number): string {
  return dayjs(day).add(days, 'day').format(DAY_FORMAT);
}

/** Today's date in `timeZone`, which is the API's business day, not the browser's. */
export function todayIn(timeZone: string, now = new Date()): string {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(now);
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((p) => p.type === type)?.value;
  return `${part('year')}-${part('month')}-${part('day')}`;
}

/**
 * A y axis for whole counts: a step of 1, 2 or 5 times a power of ten, so that `peak` fits in
 * about `steps` steps. Nothing to show still draws an axis of 0 to `steps`.
 */
export function niceScale(peak: number, steps = 4): { max: number; ticks: number[] } {
  if (peak <= 0) return { max: steps, ticks: Array.from({ length: steps + 1 }, (_, i) => i) };
  const rough = peak / steps;
  const power = 10 ** Math.max(0, Math.floor(Math.log10(rough)));
  const step = [1, 2, 5, 10].map((m) => m * power).find((s) => s >= rough) ?? 10 * power;
  const max = Math.ceil(peak / step) * step;
  return { max, ticks: Array.from({ length: max / step + 1 }, (_, i) => i * step) };
}

/** The line and the filled area of a sparkline in a `width` × `height` box. */
export function sparkline(
  values: readonly number[],
  width: number,
  height: number,
  inset = 3,
): { line: string; area: string; last: { x: number; y: number } } {
  const peak = Math.max(1, ...values);
  const span = Math.max(1, values.length - 1);
  const points = values.map((value, i) => ({
    x: (i / span) * width,
    y: inset + (1 - value / peak) * (height - 2 * inset),
  }));
  if (points.length === 0) points.push({ x: 0, y: height - inset });
  const line = points
    .map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x.toFixed(2)} ${p.y.toFixed(2)}`)
    .join(' ');
  const area = `${line} L${points.at(-1)!.x.toFixed(2)} ${height} L0 ${height} Z`;
  return { line, area, last: points.at(-1)! };
}
