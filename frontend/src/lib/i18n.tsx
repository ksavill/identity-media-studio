import { useEffect, useMemo, useState } from 'react'
import {
  SUPPORTED_LOCALES,
  normalizeLocale,
  translate,
} from './i18nCore.mjs'
import type { Locale } from './i18nCore.mjs'
import { I18nContext } from './i18nContext'
import type { I18nValue } from './i18nContext'
import { applyLocale, currentLocale, persistLocale } from './locale'
import { useI18n } from './useI18n'

export function I18nProvider({ children }: { children: React.ReactNode }) {
  const [locale, setLocaleState] = useState<Locale>(currentLocale())
  useEffect(() => {
    applyLocale(locale)
    persistLocale(locale)
  }, [locale])
  const value = useMemo<I18nValue>(() => ({
    locale,
    setLocale: (next) => setLocaleState(normalizeLocale(next)),
    t: (key, values) => translate(locale, key, values),
  }), [locale])
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>
}

export function LocaleSelector({ compact = false }: { compact?: boolean }) {
  const { locale, setLocale, t } = useI18n()
  return (
    <label className="flex items-center gap-1.5 text-xs text-zinc-500">
      <span className={compact ? 'sr-only' : ''}>{t('language.label')}</span>
      <select
        className={`input ${compact ? 'h-8 w-[4.5rem] px-1.5 text-[11px]' : 'h-8'}`}
        aria-label={t('language.label')}
        value={locale}
        onChange={(event) => setLocale(event.target.value as Locale)}
      >
        {SUPPORTED_LOCALES.map((option) => (
          <option key={option} value={option}>
            {option === 'en' ? t('language.english') : t('language.spanish')}
          </option>
        ))}
      </select>
    </label>
  )
}
