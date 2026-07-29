import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { EditProjectDetailOut, EditProjectOut } from '../lib/api'
import { useProjectScope } from '../lib/projectScope'
import { Empty, ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { formatDate } from '../lib/format'

export function EditorProjectsPage() {
  const { projectId, project } = useProjectScope()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const projects = useQuery({
    queryKey: ['edit-projects', projectId],
    queryFn: () => api.get<EditProjectOut[]>(`/projects/${projectId}/edit-projects`),
    enabled: !!projectId,
  })
  const create = useMutation({
    mutationFn: () => api.post<EditProjectDetailOut>('/edit-projects', {
      project_id: projectId,
      name: name.trim(),
      sequence_name: 'Main sequence',
    }),
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: ['edit-projects', projectId] })
      navigate(`/projects/${projectId}/editor/${created.edit_project.id}`)
    },
  })

  if (!projectId) return <ErrorNote error="Project not found." />
  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        title="Nonlinear editor"
        sub={`Non-destructive sequences, immutable revisions and delivery for ${project?.name ?? 'this project'}.`}
      />
      <section className="mb-8">
        <SectionTitle>New edit</SectionTitle>
        <form
          className="card flex flex-wrap items-end gap-3 p-4"
          onSubmit={(event) => {
            event.preventDefault()
            if (name.trim()) create.mutate()
          }}
        >
          <label className="min-w-64 flex-1">
            <span className="label">Edit project name</span>
            <input className="input" value={name} onChange={(event) => setName(event.target.value)} placeholder="Campaign cut, interview selects…" maxLength={200} />
          </label>
          <button className="btn btn-accent" disabled={!name.trim() || create.isPending}>
            {create.isPending ? 'Creating…' : 'Create edit'}
          </button>
        </form>
        {create.isError ? <div className="mt-3"><ErrorNote error={create.error} /></div> : null}
      </section>
      <section>
        <SectionTitle>Edits</SectionTitle>
        {projects.isLoading ? <Loading /> : null}
        {projects.isError ? <ErrorNote error={projects.error} /> : null}
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {(projects.data ?? []).map((edit) => (
            <Link className="card p-4 hover:border-violet-400/40" key={edit.id} to={`/projects/${projectId}/editor/${edit.id}`}>
              <div className="font-semibold text-zinc-200">{edit.name}</div>
              <div className="mt-1 text-xs text-zinc-500">Updated {formatDate(edit.updated_at)}</div>
              <div className="mt-4 text-xs font-medium text-violet-300">Open timeline →</div>
            </Link>
          ))}
        </div>
        {!projects.isLoading && !(projects.data ?? []).length ? <Empty>No edit projects yet.</Empty> : null}
      </section>
    </div>
  )
}
