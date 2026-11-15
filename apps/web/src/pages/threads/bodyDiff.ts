export interface BodyLine {
  text: string;
  /** Cleaning kept the line; removed lines are quotes, signatures and disclaimers. */
  kept: boolean;
}

export interface BodyDiff {
  lines: BodyLine[];
  /** Non-blank lines of the original, and how many of them cleaning removed. */
  total: number;
  removed: number;
}

/** Above this many line pairs, matching falls back to set membership to stay fast. */
const MAX_CELLS = 250_000;

const normalize = (line: string) => line.replace(/\s+/g, ' ').trim();

/** Indexes of `a` matched by a longest common subsequence with `b`. */
function matched(a: string[], b: string[]): Set<number> {
  if (a.length * b.length > MAX_CELLS) {
    const wanted = new Set(b);
    return new Set(a.flatMap((line, i) => (wanted.has(line) ? [i] : [])));
  }
  const width = b.length + 1;
  const table = new Uint32Array((a.length + 1) * width);
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      table[i * width + j] =
        a[i] === b[j]
          ? table[(i + 1) * width + j + 1]! + 1
          : Math.max(table[(i + 1) * width + j]!, table[i * width + j + 1]!);
    }
  }
  const found = new Set<number>();
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      found.add(i);
      i += 1;
      j += 1;
    } else if (table[(i + 1) * width + j]! >= table[i * width + j + 1]!) {
      i += 1;
    } else {
      j += 1;
    }
  }
  return found;
}

/**
 * The original body line by line, each marked kept or removed by comparing it with the
 * cleaned body. Whitespace differences are ignored; a blank line follows the next line with
 * text, so a removed block reads as one piece.
 */
export function diffBody(original: string, cleaned: string): BodyDiff {
  const raw = original.replace(/\r\n?/g, '\n').replace(/\n+$/, '').split('\n');
  const texts = raw.map(normalize);
  const content = texts.flatMap((text, i) => (text ? [i] : []));
  const target = cleaned.replace(/\r\n?/g, '\n').split('\n').map(normalize).filter(Boolean);
  const hits = matched(
    content.map((i) => texts[i]!),
    target,
  );
  const kept = new Array<boolean>(raw.length).fill(false);
  content.forEach((line, k) => {
    kept[line] = hits.has(k);
  });
  let next = true;
  for (let i = raw.length - 1; i >= 0; i--) {
    if (texts[i]) next = kept[i]!;
    else kept[i] = next;
  }
  const removed = content.filter((i) => !kept[i]).length;
  return {
    lines: raw.map((text, i) => ({ text, kept: kept[i]! })),
    total: content.length,
    removed,
  };
}
