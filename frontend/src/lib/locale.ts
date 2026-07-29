import { DEFAULT_LOCALE, detectLocale } from './i18nCore.mjs'
import type { Locale } from './i18nCore.mjs'

const STORAGE_KEY = 'studio.locale.v1'

function storedLocale(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY)
  } catch {
    return null
  }
}

let activeLocale: Locale = detectLocale(
  storedLocale(),
  navigator.languages ?? [navigator.language],
)

export function currentLocale(): Locale {
  return activeLocale || DEFAULT_LOCALE
}

export function applyLocale(locale: Locale): void {
  activeLocale = locale
  document.documentElement.lang = locale
  document.documentElement.dir = 'ltr'
}

export function persistLocale(locale: Locale): void {
  try {
    localStorage.setItem(STORAGE_KEY, locale)
  } catch {
    // Locale remains active for this page when browser storage is unavailable.
  }
}

applyLocale(activeLocale)
