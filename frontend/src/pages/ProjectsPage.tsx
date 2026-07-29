// Workspace landing: project cards with real stats plus a needs-attention
// strip (failed jobs, unmatched speakers, half-enrolled voices) — the front
// door answers "what's going on" instead of showing a bare table.

import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type {
  ProjectOut,
  ProjectTemplateId,
  ProjectTemplateOut,
  WorkspaceOverviewOut,
  WorkspaceProjectOverview,
} from '../lib/api'
import { formatDate, msToClock } from '../lib/format'
import { useUiState } from '../lib/uiState'
import { Empty, ErrorNote, Loading, PageHeader } from '../components/bits'
import { ConfirmDialog } from '../components/Dialog'
import { OnboardingWizard } from '../components/OnboardingWizard'
import { GettingStartedChecklist } from '../components/GettingStartedChecklist'

function StatPill({ label, value, to, tone = 'default' }: {
  label: string
  value: number | string
  to?: string
  tone?: 'default' | 'warn' | 'err'
}) {
  const toneClass =
    tone === 'err'
      ? 'border-red-400/30 bg-red-400/10 text-red-300'
      : tone === 'warn'
        ? 'border-amber-400/30 bg-amber-400/10 text-amber-300'
        : 'border-edge bg-panel text-zinc-300'
  const body = (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs ${toneClass} ${to ? 'transition-colors hover:border-violet-400/50' : ''}`}>
      <span className="font-semibold tabular-nums">{value}</span>
      <span className="opacity-80">{label}</span>
    </span>
  )
  return to ? <Link to={to}>{body}</Link> : body
}

function ProjectCard({ p, onDelete }: { p: WorkspaceProjectOverview; onDelete(): void }) {
  return (
    <div className="card flex flex-col gap-2 p-4 transition-all hover:-translate-y-px hover:border-edge2 hover:shadow-md">
      <div className="flex items-start gap-2">
        <Link to={`/projects/${p.id}`} className="min-w-0 flex-1 truncate text-base font-semibold text-zinc-100 hover:text-violet-300">
          {p.name}
        </Link>
        <button
          type="button"
          className="btn btn-danger shrink-0 text-xs"
          onClick={onDelete}
          aria-label={`Delete project ${p.name}`}
        >
          Delete
        </button>
      </div>
      {p.description ? <p className="truncate text-xs text-zinc-500">{p.description}</p> : null}
      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-zinc-400">
        <span>
          <span className="font-semibold text-zinc-200 tabular-nums">{p.media_count}</span> media
          {p.ready_count < p.media_count ? (
            <span className="text-amber-300"> ({p.media_count - p.ready_count} processing)</span>
          ) : null}
        </span>
        <span>
          <span className="font-semibold text-zinc-200 tabular-nums">{msToClock(p.total_duration_ms)}</span> audio
        </span>
        <span>
          <span className="font-semibold text-zinc-200 tabular-nums">{p.speaker_count}</span> speakers
          {p.unmatched_speakers > 0 ? (
            <Link to={`/projects/${p.id}/speakers`} className="text-amber-300 hover:underline"> ({p.unmatched_speakers} unmatched)</Link>
          ) : null}
        </span>
      </div>
      <div className="mt-auto flex items-center justify-between pt-1 text-[11px] text-zinc-600">
        <span>{p.last_media_at ? `last upload ${formatDate(p.last_media_at)}` : 'no media yet'}</span>
        <Link to={`/projects/${p.id}`} className="text-violet-300 hover:underline">Open →</Link>
      </div>
    </div>
  )
}

export function ProjectsPage() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [showCreate, setShowCreate] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [templateId, setTemplateId] = useState<ProjectTemplateId>('general_media')
  const [deleteTarget, setDeleteTarget] = useState<{ id: string; name: string } | null>(null)
  const [onboardingDismissed, setOnboardingDismissed] = useUiState('onboarding.dismissed', false)
  const [checklistDismissed] = useUiState('onboarding.checklist.dismissed', false)

  const overview = useQuery({
    queryKey: ['workspace-overview'],
    queryFn: () => api.get<WorkspaceOverviewOut>('/workspace/overview'),
  })
  const templates = useQuery({
    queryKey: ['project-templates'],
    queryFn: () => api.get<ProjectTemplateOut[]>('/project-templates'),
    staleTime: Infinity,
  })
  const selectedTemplate = templates.data?.find((template) => template.id === templateId)

  const create = useMutation({
    mutationFn: () => api.post<ProjectOut>('/projects', {
      name: name.trim(),
      description,
      template_id: templateId,
    }),
    onSuccess: (project) => {
      setName('')
      setDescription('')
      setTemplateId('general_media')
      setShowCreate(false)
      void queryClient.invalidateQueries({ queryKey: ['projects'] })
      void queryClient.invalidateQueries({ queryKey: ['workspace-overview'] })
      navigate(`/projects/${project.id}`)
    },
  })

  const remove = useMutation({
    mutationFn: (id: string) => api.del<void>(`/projects/${id}`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['projects'] })
      void queryClient.invalidateQueries({ queryKey: ['workspace-overview'] })
    },
  })

  const attention = overview.data?.attention
  const projects = overview.data?.projects ?? []

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        title="Projects"
        sub="Each project groups media files, speakers and jobs."
        actions={
          <button type="button" className="btn btn-accent" onClick={() => setShowCreate((v) => !v)}>
            {showCreate ? 'Close' : '+ New project'}
          </button>
        }
      />

      {showCreate ? (
        <form
          className="card mb-6 grid gap-3 px-4 py-4 md:grid-cols-[14rem_14rem_1fr_auto]"
          onSubmit={(e) => {
            e.preventDefault()
            if (name.trim()) create.mutate()
          }}
        >
          <div>
            <label className="label" htmlFor="proj-template">
              Starting template
            </label>
            <select
              id="proj-template"
              className="input"
              value={templateId}
              onChange={(event) => setTemplateId(event.target.value as ProjectTemplateId)}
            >
              {(templates.data ?? []).map((template) => (
                <option key={template.id} value={template.id}>{template.name}</option>
              ))}
            </select>
          </div>
          <div className="w-56">
            <label className="label" htmlFor="proj-name">
              Name
            </label>
            <input
              id="proj-name"
              className="input"
              value={name}
              autoFocus
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Podcast EP12"
            />
          </div>
          <div className="min-w-64 flex-1">
            <label className="label" htmlFor="proj-desc">
              Description
            </label>
            <input
              id="proj-desc"
              className="input"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="optional"
            />
          </div>
          <button type="submit" className="btn btn-accent" disabled={!name.trim() || create.isPending}>
            {create.isPending ? 'Creating…' : 'Create project'}
          </button>
          {selectedTemplate ? (
            <div className="rounded border border-edge bg-panel2 p-3 md:col-span-4">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-semibold text-zinc-200">
                  {selectedTemplate.name} · template v{selectedTemplate.version}
                </span>
                {selectedTemplate.recommended_media.map((kind) => (
                  <span className="rounded bg-violet-400/10 px-1.5 py-0.5 text-[9px] uppercase text-violet-300" key={kind}>
                    {kind}
                  </span>
                ))}
              </div>
              <p className="mt-1 text-xs text-zinc-500">{selectedTemplate.description}</p>
              <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-[10px] text-zinc-600">
                <span>
                  Pipeline: {selectedTemplate.pipeline.isolate_vocals ? 'voice isolation · ' : ''}
                  {selectedTemplate.pipeline.transcribe ? 'transcription' : 'manual'}
                  {selectedTemplate.pipeline.speaker_count
                    ? ` · ${selectedTemplate.pipeline.speaker_count} speakers`
                    : ''}
                  {selectedTemplate.pipeline.language
                    ? ` · ${selectedTemplate.pipeline.language}`
                    : ''}
                </span>
                <span>
                  Workflow: {selectedTemplate.workflow_name
                    ? `${selectedTemplate.workflow_name} (${selectedTemplate.workflow_steps.length} steps)`
                    : 'none'}
                </span>
                <span>Review: {selectedTemplate.review_focus.join(' · ')}</span>
              </div>
            </div>
          ) : null}
          {create.isError ? (
            <div className="w-full">
              <ErrorNote error={create.error} />
            </div>
          ) : null}
        </form>
      ) : null}

      {attention ? (
        <div className="mb-6 flex flex-wrap items-center gap-2">
          <StatPill label="global speakers" value={attention.global_speakers} to="/speakers" />
          <StatPill label="ready voices" value={attention.ready_profiles} to="/voices" />
          {attention.running_jobs > 0 ? (
            <StatPill label="jobs running" value={attention.running_jobs} />
          ) : null}
          {attention.failed_jobs > 0 ? (
            <StatPill label="failed jobs" value={attention.failed_jobs} to="/?jobs=failed" tone="err" />
          ) : null}
          {attention.unmatched_speakers > 0 ? (
            <StatPill label="unmatched speakers" value={attention.unmatched_speakers} to="/speakers" tone="warn" />
          ) : null}
          {attention.enrolling_profiles.length > 0 ? (
            <StatPill
              label={`voice${attention.enrolling_profiles.length === 1 ? '' : 's'} awaiting reference`}
              value={attention.enrolling_profiles.length}
              to="/voices"
              tone="warn"
            />
          ) : null}
        </div>
      ) : null}

      {remove.isError ? (
        <div className="mb-4">
          <ErrorNote error={remove.error} />
        </div>
      ) : null}

      {overview.isLoading ? (
        <Loading />
      ) : overview.isError ? (
        <ErrorNote error={overview.error} />
      ) : projects.length === 0 ? (
        onboardingDismissed ? (
          <Empty
            action={
              <>
                <button type="button" className="btn btn-accent" onClick={() => setShowCreate(true)}>
                  + New project
                </button>
                <button type="button" className="btn" onClick={() => setOnboardingDismissed(false)}>
                  Restart setup guide
                </button>
              </>
            }
          >
            No projects yet — create one to start.
          </Empty>
        ) : (
          <OnboardingWizard onDone={() => setOnboardingDismissed(true)} />
        )
      ) : (
        <>
          {!checklistDismissed ? (
            <GettingStartedChecklist projects={projects} attention={attention} />
          ) : null}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {projects.map((p) => (
              <ProjectCard key={p.id} p={p} onDelete={() => setDeleteTarget({ id: p.id, name: p.name })} />
            ))}
          </div>
        </>
      )}
      <ConfirmDialog
        open={!!deleteTarget}
        title="Delete project?"
        description={deleteTarget ? <>The project <span className="font-medium text-zinc-300">{deleteTarget.name}</span> and all of its media, segments and jobs will be permanently removed.</> : undefined}
        confirmLabel="Delete project"
        tone="danger"
        busy={remove.isPending}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => {
          if (!deleteTarget) return
          remove.mutate(deleteTarget.id, { onSuccess: () => setDeleteTarget(null) })
        }}
      />
    </div>
  )
}
