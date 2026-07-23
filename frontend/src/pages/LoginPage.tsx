import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { LoginOut, UserOut } from '../lib/api'
import { ErrorNote } from '../components/bits'

export function LoginPage({
  onLogin,
  expired = false,
  initialEmail = 'admin@studio.local',
}: {
  onLogin: (user: UserOut) => void
  expired?: boolean
  initialEmail?: string
}) {
  const [email, setEmail] = useState(initialEmail)
  const [password, setPassword] = useState('')
  const login = useMutation({
    mutationFn: () => api.post<LoginOut>('/auth/login', { email: email.trim(), password }),
    onSuccess: (result) => onLogin(result.user),
  })

  return (
    <div className="flex min-h-screen items-center justify-center bg-ink px-4 text-zinc-300">
      <form
        className="card w-full max-w-md px-7 py-7"
        onSubmit={(event) => {
          event.preventDefault()
          if (email.trim() && password) login.mutate()
        }}
      >
        <div className="text-sm font-bold tracking-widest text-zinc-100 uppercase">
          Studio <span className="text-violet-400">V4</span>
        </div>
        <h1 className="mt-5 text-xl font-semibold text-zinc-100">Sign in</h1>
        <p className="mt-1 text-sm text-zinc-500">
          {expired
            ? 'Your session expired. Sign in to resume uploads and continue working.'
            : 'Audio diarization and voice replacement studio'}
        </p>

        <label className="mt-6 block">
          <span className="label">Email</span>
          <input
            className="input mt-1 w-full"
            type="email"
            autoComplete="username"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            autoFocus
          />
        </label>
        <label className="mt-4 block">
          <span className="label">Password</span>
          <input
            className="input mt-1 w-full"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </label>
        <button
          className="btn btn-accent mt-6 w-full justify-center"
          type="submit"
          disabled={!email.trim() || !password || login.isPending}
        >
          {login.isPending ? 'Signing in…' : 'Sign in'}
        </button>
        {login.isError ? (
          <div className="mt-4"><ErrorNote error={login.error} /></div>
        ) : null}
      </form>
    </div>
  )
}

export function ChangePasswordPage({ user, onChanged }: { user: UserOut; onChanged: (user: UserOut) => void }) {
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const change = useMutation({
    mutationFn: () => api.post<UserOut>('/auth/change-password', {
      current_password: currentPassword,
      new_password: newPassword,
    }),
    onSuccess: onChanged,
  })
  const valid = currentPassword && newPassword.length >= 10 && newPassword === confirm

  return (
    <div className="flex min-h-screen items-center justify-center bg-ink px-4 text-zinc-300">
      <form
        className="card w-full max-w-md px-7 py-7"
        onSubmit={(event) => { event.preventDefault(); if (valid) change.mutate() }}
      >
        <h1 className="text-xl font-semibold text-zinc-100">Choose a new password</h1>
        <p className="mt-1 text-sm text-zinc-500">
          The seeded password for {user.email} must be changed before using the studio.
        </p>
        <label className="mt-6 block">
          <span className="label">Current password</span>
          <input className="input mt-1 w-full" type="password" autoComplete="current-password"
            value={currentPassword} onChange={(e) => setCurrentPassword(e.target.value)} autoFocus />
        </label>
        <label className="mt-4 block">
          <span className="label">New password</span>
          <input className="input mt-1 w-full" type="password" autoComplete="new-password"
            value={newPassword} onChange={(e) => setNewPassword(e.target.value)} />
          <span className="mt-1 block text-[11px] text-zinc-600">At least 10 characters.</span>
        </label>
        <label className="mt-4 block">
          <span className="label">Confirm new password</span>
          <input className="input mt-1 w-full" type="password" autoComplete="new-password"
            value={confirm} onChange={(e) => setConfirm(e.target.value)} />
        </label>
        <button className="btn btn-accent mt-6 w-full justify-center" type="submit"
          disabled={!valid || change.isPending}>
          {change.isPending ? 'Updating…' : 'Change password'}
        </button>
        {confirm && confirm !== newPassword ? <p className="mt-2 text-xs text-red-300">Passwords do not match.</p> : null}
        {change.isError ? <div className="mt-4"><ErrorNote error={change.error} /></div> : null}
      </form>
    </div>
  )
}
