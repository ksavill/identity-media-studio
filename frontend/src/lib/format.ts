// Small formatting helpers shared across pages.

import { currentLocale } from './locale'

function pad(n: number): string {
  return String(n).padStart(2, '0')
}

/**
 * Milliseconds -> clock string.
 * `tenths: false` -> "mm:ss" (media durations), `tenths: true` -> "mm:ss.s" (segment times).
 */
export function msToClock(ms: number | null | undefined, tenths = false): string {
  if (ms == null || Number.isNaN(ms)) return '–'
  const clamped = Math.max(0, ms)
  if (tenths) {
    const total = Math.round(clamped / 100) // tenths of a second
    const m = Math.floor(total / 600)
    const rem = total - m * 600
    return `${pad(m)}:${pad(Math.floor(rem / 10))}.${rem % 10}`
  }
  const totalSec = Math.round(clamped / 1000)
  return `${pad(Math.floor(totalSec / 60))}:${pad(totalSec % 60)}`
}

/** Bytes -> "12.34 MB" style string. */
export function bytesToMB(bytes: number | null | undefined): string {
  if (bytes == null || Number.isNaN(bytes)) return '–'
  const mb = bytes / (1024 * 1024)
  if (mb >= 100) return `${mb.toFixed(0)} MB`
  if (mb >= 10) return `${mb.toFixed(1)} MB`
  return `${mb.toFixed(2)} MB`
}

/** Bytes -> compact storage size with a unit suited to the value. */
export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || Number.isNaN(bytes)) return '–'
  const gib = bytes / (1024 * 1024 * 1024)
  if (gib >= 1) return `${gib.toFixed(gib >= 10 ? 1 : 2)} GB`
  return bytesToMB(bytes)
}

/** ISO timestamp -> locale short date + time. */
export function formatDate(iso: string | null | undefined): string {
  if (!iso) return '–'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '–'
  return d.toLocaleString(currentLocale(), { dateStyle: 'short', timeStyle: 'short' })
}

/** First 8 chars of an id/hash for compact display. */
export function shortId(id: string | null | undefined): string {
  return id ? id.slice(0, 8) : '–'
}
