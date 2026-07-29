import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { UserOut, UserSessionOut } from '../lib/api'
import { Empty, ErrorNote, Loading, PageHeader } from '../components/bits'
import { ConfirmDialog } from '../components/Dialog'
import { formatDate } from '../lib/format'

export function SessionsPage({ user }: { user: UserOut }) {
  const queryClient = useQueryClient()
  const [showAllUsers, setShowAllUsers] = useState(false)
  const [includeRevoked, setIncludeRevoked] = useState(false)
  const [revokeTarget, setRevokeTarget] = useState<UserSessionOut | null>(null)
  const sessions = useQuery({
    queryKey: ['user-sessions', showAllUsers, includeRevoked],
    queryFn: () => {
      const query = new URLSearchParams({
        all_users: String(user.role === 'admin' && showAllUsers),
        include_revoked: String(includeRevoked),
      })
      return api.get<UserSessionOut[]>(`/auth/sessions?${query}`)
    },
  })
  const revoke = useMutation({
    mutationFn: (session: UserSessionOut) =>
      api.del<void>(`/auth/sessions/${session.id}`).then(() => session),
    onSuccess: (revoked) => {
      setRevokeTarget(null)
      if (revoked.current) {
        window.location.assign('/')
        return
      }
      void queryClient.invalidateQueries({ queryKey: ['user-sessions'] })
    },
  })

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        title="Sessions"
        sub="Review signed-in devices and immediately revoke access. Network hints are irreversible hashes; Studio does not retain raw client IP addresses."
      />
      <div className="mb-4 flex flex-wrap items-center gap-4 text-xs text-zinc-500">
        {user.role === 'admin' ? (
          <label className="flex items-center gap-2">
            <input
              checked={showAllUsers}
              type="checkbox"
              onChange={(event) => setShowAllUsers(event.target.checked)}
            />
            Show every user
          </label>
        ) : null}
        <label className="flex items-center gap-2">
          <input
            checked={includeRevoked}
            type="checkbox"
            onChange={(event) => setIncludeRevoked(event.target.checked)}
          />
          Include revoked and expired
        </label>
        <button
          className="btn ml-auto"
          type="button"
          onClick={() => void sessions.refetch()}
        >
          Refresh
        </button>
      </div>

      {sessions.isLoading ? <Loading /> : sessions.isError ? (
        <ErrorNote error={sessions.error} />
      ) : !sessions.data?.length ? (
        <Empty>No sessions match this view.</Empty>
      ) : (
        <div className="card overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr>
                {showAllUsers ? <th className="th" scope="col">User</th> : null}
                <th className="th" scope="col">Device</th>
                <th className="th" scope="col">Status</th>
                <th className="th" scope="col">Last seen</th>
                <th className="th" scope="col">Expires</th>
                <th className="th" scope="col"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {sessions.data.map((session) => (
                <tr key={session.id}>
                  {showAllUsers ? (
                    <td className="td text-zinc-300">{session.user_email}</td>
                  ) : null}
                  <td className="td max-w-md">
                    <div className="line-clamp-2 text-zinc-300">
                      {session.user_agent || 'Unknown client'}
                    </div>
                    <div className="mt-1 font-mono text-[10px] text-zinc-600">
                      network {session.network_hash
                        ? `...${session.network_hash.slice(-8)}`
                        : 'unavailable'}
                    </div>
                  </td>
                  <td className="td">
                    <span className={
                      session.status === 'active'
                        ? 'text-emerald-300'
                        : session.status === 'revoked'
                          ? 'text-red-300'
                          : 'text-zinc-500'
                    }>
                      {session.current ? 'Current · ' : ''}
                      {session.status}
                    </span>
                    {session.revoke_reason ? (
                      <div className="mt-1 text-[10px] text-zinc-600">
                        {session.revoke_reason}
                      </div>
                    ) : null}
                  </td>
                  <td className="td text-zinc-500">{formatDate(session.last_seen_at)}</td>
                  <td className="td text-zinc-500">{formatDate(session.expires_at)}</td>
                  <td className="td text-right">
                    <button
                      className="btn btn-danger"
                      disabled={session.status !== 'active' || revoke.isPending}
                      type="button"
                      onClick={() => setRevokeTarget(session)}
                    >
                      {session.current ? 'Sign out' : 'Revoke'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {revoke.isError ? <div className="mt-3"><ErrorNote error={revoke.error} /></div> : null}
      <ConfirmDialog
        busy={revoke.isPending}
        confirmLabel={revokeTarget?.current ? 'Sign out' : 'Revoke session'}
        description={
          revokeTarget
            ? `${revokeTarget.user_email} will need to sign in again on this device. Active event streams and realtime work will stop on their next session check.`
            : undefined
        }
        open={revokeTarget !== null}
        title={revokeTarget?.current ? 'Sign out this session?' : 'Revoke this session?'}
        tone="danger"
        onCancel={() => setRevokeTarget(null)}
        onConfirm={() => {
          if (revokeTarget) revoke.mutate(revokeTarget)
        }}
      />
    </div>
  )
}
