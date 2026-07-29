// Global feedback plus terminal job/render events from the SSE buffer.

import { useEffect, useRef, useState } from 'react'
import type { StudioEvent } from '../lib/useEvents'
import { showToast, subscribeToToasts } from '../lib/toast'
import type { ToastMessage } from '../lib/toast'

type ToastInput = Omit<ToastMessage, 'id'>

const SHOW_MS = 5000
function toastFromEvent(event: StudioEvent): ToastInput | null {
  if (event.kind === 'job' && event.status === 'succeeded') {
    return { tone: 'ok', text: `${event.type ?? 'job'} finished`, persistent: false }
  }
  if (event.kind === 'job' && event.status === 'failed') {
    return { tone: 'err', text: `${event.type ?? 'job'} failed: ${event.error ?? 'unknown error'}`, persistent: true }
  }
  if (event.kind === 'render' && event.status === 'succeeded') {
    return { tone: 'ok', text: 'Voice replacement render finished', persistent: false }
  }
  if (event.kind === 'render' && event.status === 'failed') {
    return { tone: 'err', text: 'Voice replacement render failed', persistent: true }
  }
  if (event.kind === 'voice_lab' && event.status === 'succeeded') {
    return { tone: 'ok', text: 'Voice Lab output is ready', persistent: false }
  }
  if (event.kind === 'voice_lab' && event.status === 'failed') {
    return { tone: 'err', text: `Voice Lab render failed: ${event.error ?? 'unknown error'}`, persistent: true }
  }
  if (event.kind === 'speakers') {
    const matched = typeof event.matched === 'number' ? event.matched : 0
    const fresh = typeof event.new_global_speakers === 'number' ? event.new_global_speakers : 0
    return {
      tone: 'ok',
      text: `Speaker matching finished — ${matched} matched, ${fresh} new identit${fresh === 1 ? 'y' : 'ies'}`,
      persistent: false,
    }
  }
  if (event.kind === 'review') {
    const action = String(event.action ?? 'updated').replaceAll('_', ' ')
    return {
      tone: 'info',
      text: `Production review ${action}`,
      persistent: false,
    }
  }
  return null
}

export function Toasts({ events }: { events: StudioEvent[] }) {
  const [toasts, setToasts] = useState<ToastMessage[]>([])
  const seen = useRef<Set<number>>(new Set())
  const timers = useRef<Map<number, number>>(new Map())

  useEffect(() => {
    const receive = (toast: ToastMessage) => {
      setToasts((previous) => [...previous, toast].slice(-4))
      if (!toast.persistent) {
        const timer = window.setTimeout(() => {
          setToasts((previous) => previous.filter((item) => item.id !== toast.id))
          timers.current.delete(toast.id)
        }, SHOW_MS)
        timers.current.set(toast.id, timer)
      }
    }
    const unsubscribe = subscribeToToasts(receive)
    const activeTimers = timers.current
    return () => {
      unsubscribe()
      activeTimers.forEach((timer) => window.clearTimeout(timer))
      activeTimers.clear()
    }
  }, [])

  useEffect(() => {
    const latest = events[0]
    if (!latest || seen.current.has(latest.receivedAt)) return
    seen.current.add(latest.receivedAt)
    const input = toastFromEvent(latest)
    if (input) showToast(input.tone, input.text, { persistent: input.persistent })
  }, [events])

  const dismiss = (id: number) => {
    const timer = timers.current.get(id)
    if (timer) window.clearTimeout(timer)
    timers.current.delete(id)
    setToasts((previous) => previous.filter((toast) => toast.id !== id))
  }

  if (toasts.length === 0) return null
  return (
    <div className="pointer-events-none fixed right-4 bottom-14 z-50 flex max-w-[calc(100vw-2rem)] flex-col gap-2" aria-live="polite" aria-atomic="false">
      {toasts.map((toast) => (
        <div
          key={toast.id}
          role={toast.tone === 'err' ? 'alert' : 'status'}
          className={`toast-enter pointer-events-auto flex w-full max-w-sm items-start gap-3 rounded-lg border px-3 py-2.5 text-sm shadow-xl ${
            toast.tone === 'ok'
              ? 'border-emerald-400/40 bg-emerald-950/95 text-emerald-200'
              : toast.tone === 'err'
                ? 'border-red-400/40 bg-red-950/95 text-red-200'
                : 'border-violet-400/40 bg-panel text-zinc-200'
          }`}
        >
          <span className="min-w-0 flex-1 break-words leading-snug">{toast.text}</span>
          <button
            type="button"
            className="-mr-1 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-base leading-none opacity-70 hover:bg-black/10 hover:opacity-100"
            aria-label="Dismiss notification"
            onClick={() => dismiss(toast.id)}
          >
            ×
          </button>
        </div>
      ))}
    </div>
  )
}
