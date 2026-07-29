import { useCallback, useSyncExternalStore } from 'react'

/**
 * Small persisted UI-state store (localStorage-backed) for preferences that
 * should survive reloads but never belong on the server: advanced-section
 * collapse state, dismissed hints, onboarding progress, simple/advanced mode.
 * Keys are namespaced under `studio.ui.` and values are JSON-serialized.
 */

const PREFIX = 'studio.ui.'

type Listener = () => void
const listeners = new Set<Listener>()
const cache = new Map<string, unknown>()

function storageKey(key: string): string {
  return `${PREFIX}${key}`
}

export function readUiState<T>(key: string, fallback: T): T {
  if (cache.has(key)) return cache.get(key) as T
  try {
    const raw = window.localStorage.getItem(storageKey(key))
    if (raw === null) return fallback
    const parsed = JSON.parse(raw) as T
    cache.set(key, parsed)
    return parsed
  } catch {
    return fallback
  }
}

export function writeUiState<T>(key: string, value: T): void {
  cache.set(key, value)
  try {
    window.localStorage.setItem(storageKey(key), JSON.stringify(value))
  } catch {
    // Storage may be full or unavailable; in-memory cache still works for this session.
  }
  for (const listener of listeners) listener()
}

function subscribe(listener: Listener): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** React hook over readUiState/writeUiState. State is shared across all consumers of the same key. */
export function useUiState<T>(key: string, fallback: T): [T, (value: T) => void] {
  const value = useSyncExternalStore(
    subscribe,
    () => readUiState(key, fallback),
    () => fallback,
  )
  const setValue = useCallback((next: T) => writeUiState(key, next), [key])
  return [value, setValue]
}
