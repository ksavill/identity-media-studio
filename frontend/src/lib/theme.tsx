/* eslint-disable react/only-export-components */
import { createContext, useContext, useMemo, useState } from 'react'
import type { ReactNode } from 'react'

export type Theme = 'light' | 'dark'

const STORAGE_KEY = 'studio-theme'

function preferredTheme(): Theme {
  const saved = window.localStorage.getItem(STORAGE_KEY)
  if (saved === 'light' || saved === 'dark') return saved
  return window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark'
}

export function initializeTheme(): Theme {
  const theme = preferredTheme()
  document.documentElement.dataset.theme = theme
  return theme
}

interface ThemeContextValue {
  theme: Theme
  setTheme(theme: Theme): void
}

const ThemeContext = createContext<ThemeContextValue | null>(null)

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<Theme>(() => {
    const current = document.documentElement.dataset.theme
    return current === 'light' || current === 'dark' ? current : initializeTheme()
  })

  const value = useMemo<ThemeContextValue>(() => ({
    theme,
    setTheme(next) {
      document.documentElement.dataset.theme = next
      window.localStorage.setItem(STORAGE_KEY, next)
      setThemeState(next)
    },
  }), [theme])

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
}

export function useTheme(): ThemeContextValue {
  const value = useContext(ThemeContext)
  if (!value) throw new Error('useTheme must be used inside ThemeProvider')
  return value
}

export function ThemeToggle({ compact = false }: { compact?: boolean }) {
  const { theme, setTheme } = useTheme()
  const light = theme === 'light'
  const label = light ? 'Use dark theme' : 'Use light theme'

  return (
    <button
      type="button"
      className={`theme-toggle ${compact ? 'h-9 w-9 justify-center px-0' : ''}`}
      title={label}
      aria-label={label}
      onClick={() => setTheme(light ? 'dark' : 'light')}
    >
      {light ? (
        <svg aria-hidden="true" viewBox="0 0 24 24" className="h-4 w-4 fill-none stroke-current">
          <path d="M20.4 15.3A8.5 8.5 0 0 1 8.7 3.6 8.5 8.5 0 1 0 20.4 15.3Z" strokeWidth="1.8" strokeLinejoin="round" />
        </svg>
      ) : (
        <svg aria-hidden="true" viewBox="0 0 24 24" className="h-4 w-4 fill-none stroke-current">
          <circle cx="12" cy="12" r="3.5" strokeWidth="1.8" />
          <path d="M12 2v2.2M12 19.8V22M4.9 4.9l1.6 1.6M17.5 17.5l1.6 1.6M2 12h2.2M19.8 12H22M4.9 19.1l1.6-1.6M17.5 6.5l1.6-1.6" strokeWidth="1.8" strokeLinecap="round" />
        </svg>
      )}
      {!compact ? <span>{light ? 'Dark' : 'Light'}</span> : null}
    </button>
  )
}
