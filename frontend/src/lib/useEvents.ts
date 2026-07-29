import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, API_BASE, getSessionExpired, subscribeSessionState } from './api'

/** One event from the /events SSE stream. */
export interface StudioEvent {
  kind: string // job, media, revision, render, timeline, review, etc.
  job_id?: string
  media_file_id?: string
  project_id?: string
  render_id?: string
  status?: string
  progress?: number
  message?: string
  /** client-side receive time (epoch ms) */
  receivedAt: number
  [key: string]: unknown
}

const BUFFER_SIZE = 60

/**
 * Opens EventSource('/api/v1/events'), parses JSON events, invalidates the
 * matching TanStack Query keys and keeps a small recent-events buffer.
 * Mount once in the app shell.
 */
export function useEvents(): { events: StudioEvent[]; connected: boolean } {
  const queryClient = useQueryClient()
  const sessionExpired = useSyncExternalStore(
    subscribeSessionState,
    getSessionExpired,
    () => false,
  )
  const [events, setEvents] = useState<StudioEvent[]>([])
  const [connected, setConnected] = useState(false)
  const qcRef = useRef(queryClient)
  qcRef.current = queryClient

  useEffect(() => {
    if (sessionExpired) {
      setConnected(false)
      return
    }
    const es = new EventSource(`${API_BASE}/events`)

    es.onopen = () => setConnected(true)
    es.onerror = () => {
      setConnected(false)
      // EventSource hides the HTTP status. Probe auth so a 401 opens the sign-in
      // overlay and stops its automatic reconnect loop.
      void api.get('/auth/me').catch(() => undefined)
    }

    es.onmessage = (e: MessageEvent<string>) => {
      let parsed: Record<string, unknown>
      try {
        parsed = JSON.parse(e.data) as Record<string, unknown>
      } catch {
        return
      }
      const evt: StudioEvent = {
        ...parsed,
        kind: typeof parsed.kind === 'string' ? parsed.kind : 'unknown',
        receivedAt: Date.now(),
      }
      setEvents((prev) => [evt, ...prev].slice(0, BUFFER_SIZE))

      const qc = qcRef.current
      const mediaId = typeof evt.media_file_id === 'string' ? evt.media_file_id : null

      qc.invalidateQueries({ queryKey: ['workspace-overview'] })
      switch (evt.kind) {
        case 'job':
          qc.invalidateQueries({ queryKey: ['jobs'] })
          qc.invalidateQueries({ queryKey: ['project-jobs'] })
          if (evt.type === 'voice_lab') {
            qc.invalidateQueries({ queryKey: ['voice-lab-renders'] })
          }
          if (mediaId) {
            qc.invalidateQueries({ queryKey: ['media', mediaId] })
            qc.invalidateQueries({ queryKey: ['project-media'] })
          }
          if (evt.type === 'export_speakers' && evt.status === 'succeeded') {
            qc.invalidateQueries({ queryKey: ['global-speaker-exports'] })
          }
          break
        case 'media':
          qc.invalidateQueries({ queryKey: ['project-media'] })
          if (mediaId) qc.invalidateQueries({ queryKey: ['media', mediaId] })
          break
        case 'revision':
          qc.invalidateQueries({ queryKey: ['project-media'] })
          qc.invalidateQueries({ queryKey: ['project-stats'] })
          if (mediaId) {
            qc.invalidateQueries({ queryKey: ['segments', mediaId] })
            qc.invalidateQueries({ queryKey: ['revisions', mediaId] })
            qc.invalidateQueries({ queryKey: ['media', mediaId] })
          } else {
            qc.invalidateQueries({ queryKey: ['segments'] })
            qc.invalidateQueries({ queryKey: ['revisions'] })
          }
          break
        case 'render':
          qc.invalidateQueries({ queryKey: ['renders'] })
          qc.invalidateQueries({ queryKey: ['sequence-renders'] })
          qc.invalidateQueries({ queryKey: ['edit-project'] })
          if (mediaId) qc.invalidateQueries({ queryKey: ['media', mediaId] })
          break
        case 'timeline':
          qc.invalidateQueries({ queryKey: ['edit-project'] })
          qc.invalidateQueries({ queryKey: ['timeline-revisions'] })
          qc.invalidateQueries({ queryKey: ['timeline-revision-comparison'] })
          qc.invalidateQueries({ queryKey: ['sequence-renders'] })
          break
        case 'session':
          qc.invalidateQueries({ queryKey: ['user-sessions'] })
          void api.get('/auth/me').catch(() => undefined)
          break
        case 'voice_lab':
          qc.invalidateQueries({ queryKey: ['voice-lab-renders'] })
          break
        case 'speakers':
          qc.invalidateQueries({ queryKey: ['speakers'] })
          qc.invalidateQueries({ queryKey: ['global-speakers'] })
          qc.invalidateQueries({ queryKey: ['segments'] })
          qc.invalidateQueries({ queryKey: ['project-media'] })
          break
        case 'review':
          qc.invalidateQueries({ queryKey: ['reviews'] })
          if (typeof evt.thread_id === 'string') {
            qc.invalidateQueries({ queryKey: ['review-comments', evt.thread_id] })
            qc.invalidateQueries({ queryKey: ['review-activity', evt.thread_id] })
          }
          break
        case 'notification':
          qc.invalidateQueries({ queryKey: ['notifications'] })
          qc.invalidateQueries({ queryKey: ['notification-status'] })
          break
        case 'presence':
          if (typeof evt.project_id === 'string') {
            qc.invalidateQueries({ queryKey: ['presence', evt.project_id] })
          } else {
            qc.invalidateQueries({ queryKey: ['presence'] })
          }
          break
        default:
          break
      }
    }

    return () => {
      es.close()
    }
  }, [sessionExpired])

  return { events, connected }
}
