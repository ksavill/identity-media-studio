import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { UserOut, UserRole } from '../lib/api'
import { Empty, ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { ConfirmDialog } from '../components/Dialog'
import { currentLocale } from '../lib/locale'

export function UsersPage() {
  const qc = useQueryClient()
  const users = useQuery({ queryKey: ['users'], queryFn: () => api.get<UserOut[]>('/auth/users') })
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [role, setRole] = useState<UserRole>('member')
  const [disableTarget, setDisableTarget] = useState<UserOut | null>(null)
  const [roleTarget, setRoleTarget] = useState<{ user: UserOut; role: UserRole } | null>(null)
  const create = useMutation({
    mutationFn: () => api.post<UserOut>('/auth/users', {
      email: email.trim(), password, role, must_change_password: true,
    }),
    onSuccess: () => {
      setEmail(''); setPassword('')
      void qc.invalidateQueries({ queryKey: ['users'] })
    },
  })
  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Record<string, unknown> }) =>
      api.patch<UserOut>(`/auth/users/${id}`, body),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['users'] }),
  })

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader title="Users" sub="Local accounts with administrator or member access." />
      <SectionTitle>Add user</SectionTitle>
      <form className="card mb-7 grid gap-3 px-4 py-4 md:grid-cols-[1fr_1fr_10rem_auto]"
        onSubmit={(e) => { e.preventDefault(); if (email.trim() && password.length >= 10) create.mutate() }}>
        <input className="input" aria-label="New username or email" type="text" placeholder="username or person@example.com" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} />
        <div>
          <input className="input" aria-label="Temporary password" type="password" placeholder="Temporary password" value={password} onChange={(e) => setPassword(e.target.value)} />
          <span className="mt-1 block text-[11px] text-zinc-600">At least 10 characters.</span>
        </div>
        <select className="input" aria-label="New user role" value={role} onChange={(e) => setRole(e.target.value as UserRole)}>
          <option value="member">Member</option><option value="admin">Admin</option>
        </select>
        <button className="btn btn-accent" type="submit" disabled={!email.trim() || password.length < 10 || create.isPending}>Add</button>
        {create.isError ? <div className="md:col-span-4"><ErrorNote error={create.error} /></div> : null}
      </form>

      <SectionTitle>Accounts</SectionTitle>
      {users.isLoading ? <Loading /> : users.isError ? <ErrorNote error={users.error} /> : !users.data?.length ? <Empty>No users.</Empty> : (
        <div className="card overflow-x-auto"><table className="w-full text-sm"><thead><tr>
          <th scope="col" className="th">Username / email</th><th scope="col" className="th">Role</th><th scope="col" className="th">Status</th><th scope="col" className="th">Last login</th><th scope="col" className="th"><span className="sr-only">Actions</span></th>
        </tr></thead><tbody>{users.data.map((user) => <tr key={user.id}>
          <td className="td"><div className="text-zinc-200">{user.email}</div>{user.must_change_password ? <div className="text-xs text-amber-300">password change required</div> : null}</td>
          <td className="td"><select className="input" aria-label={`Role for ${user.email}`} value={user.role} onChange={(e) => setRoleTarget({ user, role: e.target.value as UserRole })}>
            <option value="member">Member</option><option value="admin">Admin</option></select></td>
          <td className="td">{user.is_active ? 'Active' : 'Disabled'}</td>
          <td className="td text-zinc-500">{user.last_login_at ? new Date(user.last_login_at).toLocaleString(currentLocale()) : 'Never'}</td>
          <td className="td text-right"><button className={user.is_active ? 'btn btn-danger' : 'btn'} onClick={() => user.is_active ? setDisableTarget(user) : update.mutate({ id: user.id, body: { is_active: true } })}>{user.is_active ? 'Disable' : 'Enable'}</button></td>
        </tr>)}</tbody></table></div>
      )}
      {update.isError ? <div className="mt-3"><ErrorNote error={update.error} /></div> : null}
      <ConfirmDialog
        busy={update.isPending}
        confirmLabel="Disable account"
        description={
          disableTarget
            ? `${disableTarget.email} will be signed out and cannot sign in until the account is enabled again.`
            : undefined
        }
        open={disableTarget !== null}
        title="Disable this account?"
        tone="danger"
        onCancel={() => setDisableTarget(null)}
        onConfirm={() => {
          if (disableTarget) {
            update.mutate(
              { id: disableTarget.id, body: { is_active: false } },
              { onSuccess: () => setDisableTarget(null) },
            )
          }
        }}
      />
      <ConfirmDialog
        busy={update.isPending}
        confirmLabel="Change role"
        description={
          roleTarget
            ? roleTarget.role === 'admin'
              ? `${roleTarget.user.email} will become an admin with full access to users, sessions, provider keys, and developer settings.`
              : `${roleTarget.user.email} will become a member and lose admin access to users, sessions, provider keys, and developer settings.`
            : undefined
        }
        open={roleTarget !== null}
        title="Change role?"
        onCancel={() => setRoleTarget(null)}
        onConfirm={() => {
          if (roleTarget) {
            update.mutate(
              { id: roleTarget.user.id, body: { role: roleTarget.role } },
              { onSuccess: () => setRoleTarget(null) },
            )
          }
        }}
      />
    </div>
  )
}
