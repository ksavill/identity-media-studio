import { useCallback, useEffect, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { API_BASE, api } from '../lib/api'
import type {
  PresenceListOut,
  PresenceParticipantOut,
  PresenceState,
  PresenceSurface,
} from '../lib/api'
import { useI18n } from '../lib/useI18n'

const HEARTBEAT_MS = 20_000

function initials(email: string): string {
  const name = email.split('@')[0] || email
  const parts = name.split(/[._+\-\s]+/).filter(Boolean)
  return (parts.length > 1 ? parts[0][0] + parts[1][0] : name.slice(0, 2))
    .toUpperCase()
}

export function ProjectPresence({
  projectId,
  surface,
  contextId = null,
  state,
}: {
  projectId: string
  surface: PresenceSurface
  contextId?: string | null
  state: PresenceState
}) {
  const { t } = useI18n()
  const clientIds = useRef(new Map<string, string>())
  const scopeKey = `${projectId}:${surface}:${contextId ?? 'workspace'}`
  let clientId = clientIds.current.get(scopeKey)
  if (!clientId) {
    clientId = crypto.randomUUID()
    clientIds.current.set(scopeKey, clientId)
  }
  const stateRef = useRef(state)
  stateRef.current = state

  const heartbeat = useCallback(async () => {
    if (!projectId || document.visibilityState === 'hidden') return
    await api.put<void>(
      `/projects/${projectId}/presence/${clientId}`,
      {
        surface,
        context_id: contextId,
        state: stateRef.current,
      },
    )
  }, [clientId, contextId, projectId, surface])

  const leave = useCallback(() => api.del<void>(
    `/projects/${projectId}/presence/${clientId}`,
  ), [clientId, projectId])

  useEffect(() => {
    void heartbeat().catch(() => undefined)
  }, [heartbeat, state])

  useEffect(() => {
    if (!projectId) return undefined
    const timer = window.setInterval(() => {
      void heartbeat().catch(() => undefined)
    }, HEARTBEAT_MS)
    const visibility = () => {
      if (document.visibilityState === 'visible') {
        void heartbeat().catch(() => undefined)
      } else {
        void leave().catch(() => undefined)
      }
    }
    const pageHide = () => {
      void fetch(
        `${API_BASE}/projects/${projectId}/presence/${clientId}`,
        {
          method: 'DELETE',
          credentials: 'same-origin',
          keepalive: true,
        },
      )
    }
    document.addEventListener('visibilitychange', visibility)
    window.addEventListener('pagehide', pageHide)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', visibility)
      window.removeEventListener('pagehide', pageHide)
      void leave().catch(() => undefined)
    }
  }, [clientId, heartbeat, leave, projectId])

  const presence = useQuery({
    queryKey: ['presence', projectId, surface],
    queryFn: () => api.get<PresenceListOut>(
      `/projects/${projectId}/presence?surface=${surface}`,
    ),
    enabled: !!projectId,
    refetchInterval: 20_000,
  })

  if (presence.isError) {
    return (
      <div className="text-[11px] text-zinc-600" role="status">
        {t('presence.unavailable')}
      </div>
    )
  }
  const people = [...(presence.data?.items ?? [])].sort((left, right) => {
    if (left.current !== right.current) return left.current ? -1 : 1
    const leftHere = left.context_id === contextId
    const rightHere = right.context_id === contextId
    if (leftHere !== rightHere) return leftHere ? -1 : 1
    return left.email.localeCompare(right.email)
  })
  if (!people.length) {
    return (
      <div className="flex items-center gap-2 text-[11px] text-zinc-600" role="status">
        <span className="h-1.5 w-1.5 rounded-full bg-zinc-700" />
        {t('presence.establishing')}
      </div>
    )
  }
  const visible = people.slice(0, 6)
  const personStateLabel = (person: PresenceParticipantOut): string => {
    const sameContext = contextId !== null && person.context_id === contextId
    if (person.state === 'editing') {
      return t(sameContext ? 'presence.editingHere' : 'presence.editing')
    }
    if (person.state === 'reviewing') {
      return t(sameContext ? 'presence.reviewingHere' : 'presence.reviewing')
    }
    return t(sameContext ? 'presence.viewingHere' : 'presence.viewing')
  }
  return (
    <div
      className="flex flex-wrap items-center gap-2 rounded-lg border border-edge bg-ink/40 px-3 py-2"
      aria-label={`Live ${surface} presence`}
      aria-live="polite"
    >
      <span className="flex items-center gap-1.5 text-[10px] font-semibold tracking-wide text-emerald-300 uppercase">
        <span className="h-1.5 w-1.5 rounded-full bg-emerald-300 shadow-[0_0_8px_rgba(110,231,183,0.65)]" />
        {t('presence.live')}
      </span>
      {visible.map((person) => (
        <span
          key={`${person.user_id}:${person.context_id ?? 'workspace'}:${person.state}`}
          className="flex items-center gap-1.5 rounded-full bg-zinc-800 px-2 py-1 text-[11px] text-zinc-300"
          title={`${person.email} · ${personStateLabel(person)}${
            person.tab_count > 1 ? ` · ${person.tab_count} tabs` : ''
          }`}
        >
          <span className="flex h-5 w-5 items-center justify-center rounded-full bg-violet-400/15 text-[9px] font-semibold text-violet-200">
            {initials(person.email)}
          </span>
          <span className="font-medium">
            {person.current ? t('presence.you') : (person.email.split('@')[0] || person.email)}
          </span>
          <span className="text-zinc-500">{personStateLabel(person)}</span>
        </span>
      ))}
      {people.length > visible.length ? (
        <span className="text-[11px] text-zinc-500">
          {t('presence.more', { count: people.length - visible.length })}
        </span>
      ) : null}
    </div>
  )
}
