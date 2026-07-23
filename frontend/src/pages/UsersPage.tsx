import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { UserOut, UserRole } from '../lib/api'
import { Empty, ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'

export function UsersPage() {
  const qc = useQueryClient()
  const users = useQuery({ queryKey: ['users'], queryFn: () => api.get<UserOut[]>('/auth/users') })
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [role, setRole] = useState<UserRole>('member')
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
        <input className="input" type="email" placeholder="person@example.com" value={email} onChange={(e) => setEmail(e.target.value)} />
        <input className="input" type="password" placeholder="Temporary password" value={password} onChange={(e) => setPassword(e.target.value)} />
        <select className="input" value={role} onChange={(e) => setRole(e.target.value as UserRole)}>
          <option value="member">Member</option><option value="admin">Admin</option>
        </select>
        <button className="btn btn-accent" type="submit" disabled={!email.trim() || password.length < 10 || create.isPending}>Add</button>
        {create.isError ? <div className="md:col-span-4"><ErrorNote error={create.error} /></div> : null}
      </form>

      <SectionTitle>Accounts</SectionTitle>
      {users.isLoading ? <Loading /> : users.isError ? <ErrorNote error={users.error} /> : !users.data?.length ? <Empty>No users.</Empty> : (
        <div className="card overflow-x-auto"><table className="w-full text-sm"><thead><tr>
          <th scope="col" className="th">Email</th><th scope="col" className="th">Role</th><th scope="col" className="th">Status</th><th scope="col" className="th">Last login</th><th scope="col" className="th"><span className="sr-only">Actions</span></th>
        </tr></thead><tbody>{users.data.map((user) => <tr key={user.id}>
          <td className="td"><div className="text-zinc-200">{user.email}</div>{user.must_change_password ? <div className="text-xs text-amber-300">password change required</div> : null}</td>
          <td className="td"><select className="input" value={user.role} onChange={(e) => update.mutate({ id: user.id, body: { role: e.target.value } })}>
            <option value="member">Member</option><option value="admin">Admin</option></select></td>
          <td className="td">{user.is_active ? 'Active' : 'Disabled'}</td>
          <td className="td text-zinc-500">{user.last_login_at ? new Date(user.last_login_at).toLocaleString() : 'Never'}</td>
          <td className="td text-right"><button className={user.is_active ? 'btn btn-danger' : 'btn'} onClick={() => update.mutate({ id: user.id, body: { is_active: !user.is_active } })}>{user.is_active ? 'Disable' : 'Enable'}</button></td>
        </tr>)}</tbody></table></div>
      )}
      {update.isError ? <div className="mt-3"><ErrorNote error={update.error} /></div> : null}
    </div>
  )
}
