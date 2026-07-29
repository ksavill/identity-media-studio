import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type {
  FaceNamingPolicyOut,
  MediaImportConflictOut,
  ProjectDeduplicationSettings,
  ProjectOut,
  ProjectProcessingQuotaOut,
  UserOut,
} from '../lib/api'
import { useProjectScope } from '../lib/projectScope'
import { bytesToMB, formatDate, shortId } from '../lib/format'
import { ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { ConfirmDialog } from '../components/Dialog'
import { PronunciationDictionary } from '../components/PronunciationDictionary'

export function ProjectSettingsPage({ user }: { user: UserOut }) {
  const { projectId, project, isLoading } = useProjectScope()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [faceEnabled, setFaceEnabled] = useState(false)
  const [faceConfidence, setFaceConfidence] = useState(0.85)
  const [faceClusteringDistance, setFaceClusteringDistance] = useState(0.35)
  const [quotaActive, setQuotaActive] = useState('')
  const [quotaDaily, setQuotaDaily] = useState('')
  const [dedupVisibility, setDedupVisibility] = useState<ProjectDeduplicationSettings['visibility']>('project_only')
  const [conflictNotes, setConflictNotes] = useState<Record<string, string>>({})
  const facePolicy = useQuery({
    queryKey: ['face-naming-policy', projectId],
    queryFn: () => api.get<FaceNamingPolicyOut | null>(`/projects/${projectId}/face-naming-policy`),
    enabled: !!projectId,
  })
  const processingQuota = useQuery({
    queryKey: ['project-processing-quota', projectId],
    queryFn: () => api.get<ProjectProcessingQuotaOut>(
      `/projects/${projectId}/processing-quota`,
    ),
    enabled: !!projectId,
    refetchInterval: 5_000,
  })
  const deduplication = useQuery({
    queryKey: ['project-deduplication', projectId],
    queryFn: () => api.get<ProjectDeduplicationSettings>(
      `/projects/${projectId}/deduplication`,
    ),
    enabled: !!projectId,
  })
  const importConflicts = useQuery({
    queryKey: ['media-import-conflicts', projectId, 'pending'],
    queryFn: () => api.get<MediaImportConflictOut[]>(
      `/media-import-conflicts?project_id=${projectId}&status=pending`,
    ),
    enabled: !!projectId && user.role === 'admin',
  })

  useEffect(() => {
    if (!project) return
    setName(project.name)
    setDescription(project.description ?? '')
  }, [project])

  useEffect(() => {
    const policy = facePolicy.data
    setFaceEnabled(policy?.enabled ?? false)
    setFaceConfidence(policy?.minimum_confidence ?? 0.85)
    setFaceClusteringDistance(policy?.clustering_distance ?? 0.35)
  }, [facePolicy.data])

  useEffect(() => {
    if (!processingQuota.data) return
    setQuotaActive(
      processingQuota.data.max_active_submissions == null
        ? ''
        : String(processingQuota.data.max_active_submissions),
    )
    setQuotaDaily(
      processingQuota.data.max_daily_submissions == null
        ? ''
        : String(processingQuota.data.max_daily_submissions),
    )
  }, [processingQuota.data])

  useEffect(() => {
    if (deduplication.data) setDedupVisibility(deduplication.data.visibility)
  }, [deduplication.data])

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
  const saveFacePolicy = useMutation({
    mutationFn: () => api.put<FaceNamingPolicyOut>(`/projects/${projectId}/face-naming-policy`, {
      enabled: faceEnabled,
      minimum_confidence: faceConfidence,
      clustering_distance: faceClusteringDistance,
    }),
    onSuccess: (updated) => {
      queryClient.setQueryData(['face-naming-policy', projectId], updated)
    },
  })
  const saveProcessingQuota = useMutation({
    mutationFn: () => api.put<ProjectProcessingQuotaOut>(
      `/projects/${projectId}/processing-quota`,
      {
        max_active_submissions: quotaActive ? Number(quotaActive) : null,
        max_daily_submissions: quotaDaily ? Number(quotaDaily) : null,
      },
    ),
    onSuccess: (updated) => {
      queryClient.setQueryData(['project-processing-quota', projectId], updated)
    },
  })
  const saveDeduplication = useMutation({
    mutationFn: () => api.put<ProjectDeduplicationSettings>(
      `/projects/${projectId}/deduplication`,
      { visibility: dedupVisibility },
    ),
    onSuccess: (updated) => {
      queryClient.setQueryData(['project-deduplication', projectId], updated)
    },
  })
  const resolveImportConflict = useMutation({
    mutationFn: ({
      conflict,
      resolution,
    }: {
      conflict: MediaImportConflictOut
      resolution: MediaImportConflictOut['allowed_resolutions'][number]
    }) => api.post<MediaImportConflictOut>(
      `/media-import-conflicts/${conflict.id}/resolve`,
      {
        resolution,
        note: conflictNotes[conflict.id]?.trim(),
      },
    ),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ['media-import-conflicts', projectId],
      })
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

      <PronunciationDictionary projectId={projectId} />

      <section className="mb-8">
        <SectionTitle>Photo identity review</SectionTitle>
        <form
          className="card space-y-4 p-5"
          onSubmit={(event) => {
            event.preventDefault()
            saveFacePolicy.mutate()
          }}
        >
          <label className="flex items-start gap-3">
            <input
              className="mt-1"
              type="checkbox"
              checked={faceEnabled}
              onChange={(event) => setFaceEnabled(event.target.checked)}
            />
            <span>
              <span className="block text-sm font-medium text-zinc-200">Enable automatic face-name suggestions</span>
              <span className="mt-1 block text-xs leading-relaxed text-zinc-500">
                This enables evaluated face analysis. Matches at or above the calibrated
                confidence threshold are applied automatically.
              </span>
            </span>
          </label>
          <div className="grid gap-3 md:grid-cols-2">
            <label>
              <span className="label">Minimum calibrated confidence</span>
              <input className="input" type="number" min="0" max="1" step="0.01" value={faceConfidence} onChange={(event) => setFaceConfidence(Number(event.target.value))} />
            </label>
            <label>
              <span className="label">Unknown-face cluster distance</span>
              <input className="input" type="number" min="0" max="2" step="0.01" value={faceClusteringDistance} onChange={(event) => setFaceClusteringDistance(Number(event.target.value))} />
            </label>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <button className="btn btn-accent" disabled={saveFacePolicy.isPending}>
              {saveFacePolicy.isPending ? 'Saving…' : 'Save face matching settings'}
            </button>
            {saveFacePolicy.isSuccess ? <span className="text-xs text-emerald-300">Saved</span> : null}
          </div>
          {facePolicy.isError ? <ErrorNote error={facePolicy.error} /> : null}
          {saveFacePolicy.isError ? <ErrorNote error={saveFacePolicy.error} /> : null}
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

      <section className="mb-8">
        <SectionTitle>Processing quotas</SectionTitle>
        <form
          className="card space-y-4 p-5"
          onSubmit={(event) => {
            event.preventDefault()
            if (user.role === 'admin') saveProcessingQuota.mutate()
          }}
        >
          <p className="text-xs leading-relaxed text-zinc-500">
            Root processing requests are counted atomically across API processes. Chained
            pipeline stages remain part of their root request and do not consume a second
            submission.
          </p>
          {processingQuota.data ? (
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="rounded-lg border border-edge bg-ink/40 p-3">
                <div className="text-[10px] font-semibold tracking-wider text-zinc-500 uppercase">Active now</div>
                <div className="mt-1 text-lg font-semibold text-zinc-200">
                  {processingQuota.data.active_submissions}
                  <span className="text-sm font-normal text-zinc-500"> / {processingQuota.data.effective_max_active_submissions}</span>
                </div>
              </div>
              <div className="rounded-lg border border-edge bg-ink/40 p-3">
                <div className="text-[10px] font-semibold tracking-wider text-zinc-500 uppercase">Submitted today</div>
                <div className="mt-1 text-lg font-semibold text-zinc-200">
                  {processingQuota.data.daily_submissions}
                  <span className="text-sm font-normal text-zinc-500"> / {processingQuota.data.effective_max_daily_submissions}</span>
                </div>
                <div className="mt-1 text-[10px] text-zinc-600">
                  Resets {formatDate(processingQuota.data.daily_reset_at)}
                </div>
              </div>
            </div>
          ) : null}
          <div className="grid gap-3 sm:grid-cols-2">
            <label>
              <span className="label">Maximum active submissions</span>
              <input
                className="input"
                type="number"
                min="1"
                max="100000"
                disabled={user.role !== 'admin'}
                value={quotaActive}
                placeholder={String(processingQuota.data?.effective_max_active_submissions ?? 50)}
                onChange={(event) => setQuotaActive(event.target.value)}
              />
              <span className="mt-1 block text-[11px] text-zinc-600">Blank inherits the workspace default.</span>
            </label>
            <label>
              <span className="label">Maximum root submissions per UTC day</span>
              <input
                className="input"
                type="number"
                min="1"
                max="1000000"
                disabled={user.role !== 'admin'}
                value={quotaDaily}
                placeholder={String(processingQuota.data?.effective_max_daily_submissions ?? 1000)}
                onChange={(event) => setQuotaDaily(event.target.value)}
              />
              <span className="mt-1 block text-[11px] text-zinc-600">Blank inherits the workspace default.</span>
            </label>
          </div>
          {user.role === 'admin' ? (
            <div className="flex items-center gap-3">
              <button
                className="btn btn-accent"
                disabled={saveProcessingQuota.isPending}
                type="submit"
              >
                {saveProcessingQuota.isPending ? 'Saving…' : 'Save processing quotas'}
              </button>
              {saveProcessingQuota.isSuccess ? <span className="text-xs text-emerald-300">Saved</span> : null}
            </div>
          ) : (
            <p className="text-xs text-zinc-600">Only an administrator can change these limits.</p>
          )}
          {processingQuota.isError ? <ErrorNote error={processingQuota.error} /> : null}
          {saveProcessingQuota.isError ? <ErrorNote error={saveProcessingQuota.error} /> : null}
        </form>
      </section>

      <section className="mb-8">
        <SectionTitle>Workspace duplicate visibility</SectionTitle>
        <form
          className="card space-y-4 p-5"
          onSubmit={(event) => {
            event.preventDefault()
            if (user.role === 'admin') saveDeduplication.mutate()
          }}
        >
          <p className="text-xs leading-relaxed text-zinc-500">
            Source blobs are content-addressed across the workspace. This setting controls
            whether an exact SHA-256 match may disclose this project&apos;s media metadata
            to a duplicate lookup started from another project.
          </p>
          <label className="block max-w-xl">
            <span className="label">Cross-project disclosure</span>
            <select
              className="input"
              value={dedupVisibility}
              disabled={user.role !== 'admin' || deduplication.isLoading}
              onChange={(event) => setDedupVisibility(
                event.target.value as ProjectDeduplicationSettings['visibility'],
              )}
            >
              <option value="project_only">Project only (recommended)</option>
              <option value="administrators">Workspace administrators</option>
              <option value="workspace">All authenticated workspace members</option>
            </select>
          </label>
          <div className="flex flex-wrap items-center gap-3">
            <button
              className="btn btn-accent"
              disabled={user.role !== 'admin' || saveDeduplication.isPending}
            >
              {saveDeduplication.isPending ? 'Saving…' : 'Save duplicate visibility'}
            </button>
            {saveDeduplication.isSuccess ? <span className="text-xs text-emerald-300">Saved</span> : null}
            {user.role !== 'admin' ? <span className="text-xs text-zinc-600">Administrator access is required.</span> : null}
          </div>
          {deduplication.isError ? <ErrorNote error={deduplication.error} /> : null}
          {saveDeduplication.isError ? <ErrorNote error={saveDeduplication.error} /> : null}
        </form>
      </section>

      {user.role === 'admin' ? (
        <section className="mb-8">
          <SectionTitle>Import conflict review</SectionTitle>
          <div className="card space-y-3 p-5">
            <p className="text-xs leading-relaxed text-zinc-500">
              Watched-folder and bulk imports stop before silently skipping an exact
              duplicate or accepting different content with an existing filename.
              Confirm what should happen; the original source is rechecked before any
              reviewed import or sidecar attachment.
            </p>
            {importConflicts.isLoading ? <Loading /> : null}
            {(importConflicts.data ?? []).map((conflict) => {
              const note = conflictNotes[conflict.id] ?? ''
              const busy = resolveImportConflict.isPending
                && resolveImportConflict.variables?.conflict.id === conflict.id
              return (
                <article
                  key={conflict.id}
                  className="rounded-lg border border-edge bg-ink/35 p-4"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="text-sm font-medium text-zinc-200">
                        {conflict.source_name}
                      </div>
                      <div className="mt-1 text-xs text-zinc-500">
                        {conflict.type === 'exact_duplicate'
                          ? 'Exact content already exists'
                          : 'Filename exists with different content'}
                        {' · '}{bytesToMB(conflict.incoming_size_bytes)}
                        {' · detected '}{formatDate(conflict.created_at)}
                      </div>
                      {conflict.existing_media_id ? (
                        <Link
                          className="mt-1 inline-block text-xs text-violet-300 hover:underline"
                          to={`/media/${conflict.existing_media_id}`}
                        >
                          Open existing {conflict.existing_media_name ?? 'media'}
                        </Link>
                      ) : null}
                      {conflict.sidecars.length ? (
                        <div className="mt-1 text-[11px] text-zinc-600">
                          {conflict.sidecars.length} reviewed sidecar{conflict.sidecars.length === 1 ? '' : 's'} available
                        </div>
                      ) : null}
                    </div>
                    <span className="chip">{conflict.type.replaceAll('_', ' ')}</span>
                  </div>
                  <label className="mt-3 block">
                    <span className="label">Resolution note</span>
                    <input
                      className="input"
                      value={note}
                      maxLength={2000}
                      placeholder="Why is this resolution appropriate?"
                      onChange={(event) => setConflictNotes((current) => ({
                        ...current,
                        [conflict.id]: event.target.value,
                      }))}
                    />
                  </label>
                  <div className="mt-3 flex flex-wrap gap-2">
                    {conflict.allowed_resolutions.map((resolution) => (
                      <button
                        key={resolution}
                        type="button"
                        className={resolution === 'keep_existing' ? 'btn' : 'btn btn-accent'}
                        disabled={busy || note.trim().length < 3}
                        onClick={() => resolveImportConflict.mutate({
                          conflict,
                          resolution,
                        })}
                      >
                        {busy
                          ? 'Resolving…'
                          : resolution === 'keep_existing'
                            ? 'Keep existing'
                            : resolution === 'import_new'
                              ? 'Import as new media'
                              : 'Attach reviewed sidecars'}
                      </button>
                    ))}
                  </div>
                </article>
              )
            })}
            {!importConflicts.isLoading && !(importConflicts.data ?? []).length ? (
              <p className="text-sm text-zinc-600">No pending import conflicts.</p>
            ) : null}
            {importConflicts.isError ? <ErrorNote error={importConflicts.error} /> : null}
            {resolveImportConflict.isError ? <ErrorNote error={resolveImportConflict.error} /> : null}
          </div>
        </section>
      ) : null}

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
