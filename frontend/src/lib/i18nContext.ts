import { createContext } from 'react'
import type { Locale } from './i18nCore.mjs'

export interface I18nValue {
  locale: Locale
  setLocale: (locale: Locale) => void
  t: (
    key: string,
    values?: Readonly<Record<string, string | number>>,
  ) => string
}

export const I18nContext = createContext<I18nValue | null>(null)
