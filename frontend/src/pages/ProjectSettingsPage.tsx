import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { ProjectOut } from '../lib/api'
import { useProjectScope } from '../lib/projectScope'
import { formatDate, shortId } from '../lib/format'
import { ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { ConfirmDialog } from '../components/Dialog'

export function ProjectSettingsPage() {
  const { projectId, project, isLoading } = useProjectScope()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)

  useEffect(() => {
    if (!project) return
    setName(project.name)
    setDescription(project.description ?? '')
  }, [project])

  const save = useMutation({
    mutationFn: () => api.patch<ProjectOut>(`/projects/${projectId}`, {
      name: name.trim(),
      description,
    }),
    onSuccess: (updated) => {
      queryClient.setQueryData(['project', projectId], updated)
      void queryClient.invalidateQueries({ queryKey: ['projects'] })
    },
  })
  const remove = useMutation({
    mutationFn: () => api.del<void>(`/projects/${projectId}`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['projects'] })
      navigate('/')
    },
  })

  if (isLoading) return <Loading />
  if (!projectId || !project) return <ErrorNote error="Project not found." />
  const dirty = name.trim() !== project.name || description !== (project.description ?? '')

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Project settings"
        sub={<><Link to={`/projects/${projectId}`} className="hover:text-violet-300">{project.name}</Link> / settings</>}
      />

      <section className="mb-8">
        <SectionTitle>Project details</SectionTitle>
        <form
          className="card space-y-4 p-5"
          onSubmit={(event) => {
            event.preventDefault()
            if (dirty && name.trim()) save.mutate()
          }}
        >
          <label className="block">
            <span className="label">Name</span>
            <input className="input max-w-xl" value={name} maxLength={200} onChange={(event) => setName(event.target.value)} />
          </label>
          <label className="block">
            <span className="label">Description</span>
            <textarea className="input min-h-24 resize-y" value={description} onChange={(event) => setDescription(event.target.value)} placeholder="What belongs in this project?" />
          </label>
          <div className="flex items-center gap-3">
            <button type="submit" className="btn btn-accent" disabled={!dirty || !name.trim() || save.isPending}>
              {save.isPending ? 'Saving…' : 'Save project'}
            </button>
            {save.isSuccess && !dirty ? <span className="text-xs text-emerald-300">Saved</span> : null}
          </div>
          {save.isError ? <ErrorNote error={save.error} /> : null}
        </form>
      </section>

      <section className="mb-8">
        <SectionTitle>Scope</SectionTitle>
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="card p-4">
            <div className="text-xs font-semibold tracking-wider text-zinc-400 uppercase">Project identity</div>
            <dl className="mt-3 space-y-2 text-sm">
              <div className="flex justify-between gap-4"><dt className="text-zinc-500">ID</dt><dd className="mono">{shortId(project.id)}</dd></div>
              <div className="flex justify-between gap-4"><dt className="text-zinc-500">Created</dt><dd className="text-zinc-400">{project.created_at ? formatDate(project.created_at) : '—'}</dd></div>
            </dl>
          </div>
          <div className="card p-4">
            <div className="text-xs font-semibold tracking-wider text-zinc-400 uppercase">System configuration</div>
            <p className="mt-2 text-sm leading-relaxed text-zinc-500">
              Provider credentials and engine defaults are shared by the workspace, not stored in an individual project.
            </p>
            <Link to="/settings" className="btn mt-3">Open system settings</Link>
          </div>
        </div>
      </section>

      <section>
        <SectionTitle>Danger zone</SectionTitle>
        <div className="card border-red-400/20 p-5">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <div className="font-medium text-zinc-200">Delete this project</div>
              <p className="mt-1 text-xs text-zinc-500">Media, segments, project speakers, renders and jobs in this project will be removed.</p>
            </div>
            <button
              type="button"
              className="btn btn-danger"
              disabled={remove.isPending}
              onClick={() => setConfirmDelete(true)}
            >
              {remove.isPending ? 'Deleting…' : 'Delete project'}
            </button>
          </div>
          {remove.isError ? <div className="mt-3"><ErrorNote error={remove.error} /></div> : null}
        </div>
      </section>
      <ConfirmDialog
        open={confirmDelete}
        title="Delete project?"
        description={<><span className="font-medium text-zinc-300">{project.name}</span> and all media, segments, project speakers, renders, and jobs in it will be permanently removed.</>}
        confirmLabel="Delete project"
        tone="danger"
        busy={remove.isPending}
        onCancel={() => setConfirmDelete(false)}
        onConfirm={() => remove.mutate()}
      />
    </div>
  )
}
