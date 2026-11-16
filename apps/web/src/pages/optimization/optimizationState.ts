import type { SnapshotChange } from '@/api/configs';
import en from '@/locales/en.json';

export const OPTIMIZATION_SECTIONS = [
  'confirmations',
  'suggestions',
  'changes',
  'evaluation',
  'examples',
  'reprocess',
  'trend',
] as const;
export type OptimizationSection = (typeof OPTIMIZATION_SECTIONS)[number];

const DEFAULT_SECTION: OptimizationSection = 'confirmations';

export function readSection(search: URLSearchParams): OptimizationSection {
  const value = search.get('section');
  return OPTIMIZATION_SECTIONS.find((section) => section === value) ?? DEFAULT_SECTION;
}

/** The query string of a section; the default one has none. */
export function sectionSearch(section: OptimizationSection): string {
  return section === DEFAULT_SECTION ? '' : `?section=${section}`;
}

export type ConfigArea = keyof typeof en.optimization.changes.areas;

/** A snapshot root key the console names; others show as is. */
export const isConfigArea = (key: string): key is ConfigArea =>
  Object.hasOwn(en.optimization.changes.areas, key);

export interface AreaChanges {
  area: string;
  changes: SnapshotChange[];
}

/** Changes under their snapshot root key, in the order the API lists them. */
export function groupByArea(changes: SnapshotChange[]): AreaChanges[] {
  const areas = new Map<string, SnapshotChange[]>();
  for (const change of changes) {
    const area = change.path[0] ?? '';
    areas.set(area, [...(areas.get(area) ?? []), change]);
  }
  return [...areas].map(([area, list]) => ({ area, changes: list }));
}

type Scalar = string | number | boolean;

const isScalar = (value: unknown): value is Scalar =>
  ['string', 'number', 'boolean'].includes(typeof value);

/** Entries a list of plain values gained and lost; null when either side is not such a list. */
export function listDelta(
  before: unknown,
  after: unknown,
): { added: Scalar[]; removed: Scalar[] } | null {
  const list = (value: unknown) =>
    value === null || value === undefined
      ? []
      : Array.isArray(value) && value.every(isScalar)
        ? value
        : null;
  const old = list(before);
  const next = list(after);
  if (!old || !next || (!Array.isArray(before) && !Array.isArray(after))) return null;
  return {
    added: next.filter((value) => !old.includes(value)),
    removed: old.filter((value) => !next.includes(value)),
  };
}

/** A snapshot value as text; a compiled pattern reads as its source. */
export function valueText(value: unknown): string {
  if (isScalar(value)) return String(value);
  if (
    value !== null &&
    typeof value === 'object' &&
    'pattern' in value &&
    typeof value.pattern === 'string' &&
    Object.keys(value).every((key) => key === 'pattern' || key === 'flags')
  ) {
    return `/${value.pattern}/`;
  }
  return JSON.stringify(value, null, 2);
}
