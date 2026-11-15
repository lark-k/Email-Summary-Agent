import type { Language } from '@/i18n';

/** Two letters for an avatar: first and last word of a name, or the start of an address. */
export function initials(name: string | null | undefined): string {
  const source = name?.trim().replace(/<.*>/, '').trim() || '?';
  const local = source.includes('@') ? source.split('@')[0]! : source;
  const parts = local.split(/[\s._-]+/).filter(Boolean);
  const letters =
    parts.length > 1 ? `${parts[0]![0]}${parts.at(-1)![0]}` : (parts[0] ?? local).slice(0, 2);
  return letters.toUpperCase();
}

/** A stable hue for a name, so the same customer keeps the same avatar colour. */
export function hueOf(text: string | null | undefined): number {
  let hash = 0;
  for (const char of text ?? '') hash = (hash * 31 + char.charCodeAt(0)) | 0;
  return Math.abs(hash) % 360;
}

interface Summaries {
  summary_en: string | null;
  summary_zh: string | null;
}

/** The summary in the console language; the other language stands in when one is missing. */
export function summaryIn({ summary_en, summary_zh }: Summaries, language: Language) {
  return language === 'zh-CN' ? summary_zh || summary_en : summary_en || summary_zh;
}
