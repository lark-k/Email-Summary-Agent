import { describe, expect, it } from 'vitest';

import en from '../src/locales/en.json';
import zhCN from '../src/locales/zh-CN.json';

import { compareLocales, flatten } from './check-locales.mjs';

describe('flatten', () => {
  it('indexes nested keys and list items', () => {
    const leaves = flatten({ a: { b: 'x', list: ['y', 'z'] } });
    expect([...leaves]).toEqual([
      ['a.b', 'x'],
      ['a.list.0', 'y'],
      ['a.list.1', 'z'],
    ]);
  });
});

describe('compareLocales', () => {
  const reference = { title: 'Hello {{name}}', items: ['one', 'two'], nested: { ok: 'OK' } };

  it('accepts a matching locale', () => {
    const locale = { title: '你好 {{name}}', items: ['一', '二'], nested: { ok: '好' } };
    expect(compareLocales(reference, locale)).toEqual([]);
  });

  it('reports missing, extra, empty and mismatched entries', () => {
    const locale = {
      title: '你好 {{user}}',
      items: ['一'],
      nested: { ok: ' ', other: '多余' },
    };
    expect(compareLocales(reference, locale)).toEqual([
      'placeholders differ: title',
      'missing key: items.1',
      'empty text: nested.ok',
      'extra key: nested.other',
    ]);
  });

  it('reports values that are not text', () => {
    expect(compareLocales({ a: 'x' }, { a: { b: 'x' } })).toEqual([
      'missing key: a',
      'extra key: a.b',
    ]);
    expect(compareLocales({ a: 'x' }, { a: 1 })).toEqual(['not text: a']);
  });

  it('finds no problems in the shipped locale files', () => {
    expect(compareLocales(en, en)).toEqual([]);
    expect(compareLocales(en, zhCN)).toEqual([]);
  });
});
