// Checks that every locale file has exactly the keys of en.json, with the same placeholders.
// Usage: node scripts/check-locales.mjs (exits with 1 and lists the problems otherwise).
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const LOCALES_DIR = join(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'locales');
const REFERENCE = 'en.json';

/** Leaves by dotted path; list items are indexed, so lists must have the same length. */
export function flatten(value, prefix = '', leaves = new Map()) {
  if (value !== null && typeof value === 'object') {
    for (const [key, child] of Object.entries(value)) {
      flatten(child, prefix ? `${prefix}.${key}` : key, leaves);
    }
  } else {
    leaves.set(prefix, value);
  }
  return leaves;
}

function placeholders(text) {
  return [...text.matchAll(/\{\{\s*([\w.]+)\s*\}\}/g)].map((match) => match[1]).sort();
}

/** Problems with `locale` measured against `reference`, one line each. */
export function compareLocales(reference, locale) {
  const expected = flatten(reference);
  const actual = flatten(locale);
  const problems = [];
  for (const [key, text] of expected) {
    if (!actual.has(key)) {
      problems.push(`missing key: ${key}`);
      continue;
    }
    const value = actual.get(key);
    if (typeof value !== 'string') {
      problems.push(`not text: ${key}`);
    } else if (value.trim() === '') {
      problems.push(`empty text: ${key}`);
    } else if (
      typeof text === 'string' &&
      placeholders(text).join() !== placeholders(value).join()
    ) {
      problems.push(`placeholders differ: ${key}`);
    }
  }
  for (const key of actual.keys()) {
    if (!expected.has(key)) problems.push(`extra key: ${key}`);
  }
  return problems;
}

function main() {
  const read = (file) => JSON.parse(readFileSync(join(LOCALES_DIR, file), 'utf8'));
  const files = readdirSync(LOCALES_DIR).filter((file) => file.endsWith('.json'));
  const reference = read(REFERENCE);
  let count = 0;
  // The reference is checked against itself too, which catches empty or non-text values.
  for (const file of files) {
    for (const problem of compareLocales(reference, read(file))) {
      console.error(`${file}: ${problem}`);
      count += 1;
    }
  }
  if (count > 0) {
    console.error(`${count} locale problem(s).`);
    process.exit(1);
  }
  console.log(`Locale keys match in ${files.join(', ')}.`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main();
}
