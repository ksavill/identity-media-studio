export type Locale = 'en' | 'es'

export const SUPPORTED_LOCALES: readonly Locale[]
export const DEFAULT_LOCALE: Locale
export const MESSAGES: Readonly<Record<Locale, Readonly<Record<string, string>>>>

export function normalizeLocale(value: unknown): Locale
export function detectLocale(stored: string | null, languages?: readonly string[]): Locale
export function translate(
  locale: Locale | string,
  key: string,
  values?: Readonly<Record<string, string | number>>,
): string
