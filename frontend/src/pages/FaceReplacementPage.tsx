import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { API_BASE, api } from '../lib/api'
import type {
  EditProjectDetailOut,
  EditProjectOut,
  FaceReplacementOut,
  FaceReplacementPreviewOut,
  IdentityPage,
  IdentityReferenceOut,
  JobOut,
  MediaOut,
  PhotoFaceOut,
  ReadinessOut,
} from '../lib/api'
import { useProjectScope } from '../lib/projectScope'
import { Empty, ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { formatDate, shortId } from '../lib/format'
import { showToast } from '../lib/toast'

export function FaceReplacementPage() {
  const { projectId, project } = useProjectScope()
  const [searchParams] = useSearchParams()
  const queryClient = useQueryClient()
  const [mediaId, setMediaId] = useState(searchParams.get('media') ?? '')
  const [observationId, setObservationId] = useState('')
  const [targetIdentityId, setTargetIdentityId] = useState('')
  const [targetReferenceId, setTargetReferenceId] = useState('')
  const [disclosure, setDisclosure] = useState('Synthetic face replacement.')
  const [parentRequestId, setParentRequestId] = useState<string | null>(null)
  const [revisionReason, setRevisionReason] = useState('')
  const [revisionParameters, setRevisionParameters] = useState<Record<string, unknown> | null>(null)
  const [sourceStartMs, setSourceStartMs] = useState('')
  const [sourceEndMs, setSourceEndMs] = useState('')
  const [editProjectId, setEditProjectId] = useState('')
  const [editSequenceId, setEditSequenceId] = useState('')
  const [timelineRevisionId, setTimelineRevisionId] = useState('')
  const [timelineClipId, setTimelineClipId] = useState('')
  const readiness = useQuery({
    queryKey: ['health', 'ready'],
    queryFn: () => api.get<ReadinessOut>('/health/ready'),
    retry: false,
    staleTime: 30_000,
  })
  const replacementAvailable = readiness.data?.capabilities?.replacement === true
  const media = useQuery({
    queryKey: ['project-media', projectId],
    queryFn: () => api.get<MediaOut[]>(`/projects/${projectId}/media`),
    enabled: !!projectId && replacementAvailable,
  })
  const faces = useQuery({
    queryKey: ['photo-faces', mediaId],
    queryFn: () => api.get<PhotoFaceOut[]>(`/media/${mediaId}/faces`),
    enabled: !!mediaId && replacementAvailable,
  })
  const identities = useQuery({
    queryKey: ['identities', 'face-replacement'],
    queryFn: () => api.get<IdentityPage>('/identities?limit=500'),
    enabled: replacementAvailable,
  })
  const references = useQuery({
    queryKey: ['identity-references', targetIdentityId],
    queryFn: () => api.get<IdentityReferenceOut[]>(`/identities/${targetIdentityId}/references`),
    enabled: !!targetIdentityId && replacementAvailable,
  })
  const requests = useQuery({
    queryKey: ['face-replacements', projectId],
    queryFn: () => api.get<FaceReplacementOut[]>(`/face-replacements?project_id=${projectId}`),
    enabled: !!projectId,
    refetchInterval: 5000,
  })
  const editProjects = useQuery({
    queryKey: ['edit-projects', projectId],
    queryFn: () => api.get<EditProjectOut[]>(`/projects/${projectId}/edit-projects`),
    enabled: !!projectId && replacementAvailable,
  })
  const editProject = useQuery({
    queryKey: ['edit-project', editProjectId],
    queryFn: () => api.get<EditProjectDetailOut>(`/edit-projects/${editProjectId}`),
    enabled: !!editProjectId && replacementAvailable,
  })
  const selectedMedia = (media.data ?? []).find((row) => row.id === mediaId)
  const selectedFace = (faces.data ?? []).find(
    (face) => face.observation.id === observationId,
  )
  const isVideo = selectedMedia?.kind === 'video' || selectedMedia?.kind === 'compound'
  const validSourceScope = !isVideo || (
    sourceStartMs !== ''
    && sourceEndMs !== ''
    && Number(sourceEndMs) > Number(sourceStartMs)
    && Number(sourceStartMs) >= (selectedFace?.observation.start_ms ?? 0)
    && Number(sourceEndMs) <= (selectedFace?.observation.end_ms ?? 0)
  )
  const editorClipOptions = (editProject.data?.sequences ?? []).flatMap((sequence) => {
    const revision = editProject.data?.current_revisions[sequence.id]
    if (!revision) return []
    return revision.snapshot.tracks.flatMap((track) => track.clips
      .filter((clip) => clip.media_file_id === mediaId)
      .map((clip) => ({
        value: `${sequence.id}|${revision.id}|${clip.id}`,
        label: `${sequence.name} · revision ${revision.revision} · ${clip.name || shortId(clip.id)}`,
      })))
  })
  useEffect(() => {
    if (!parentRequestId) {
      setObservationId('')
      setSourceStartMs('')
      setSourceEndMs('')
      setEditProjectId('')
      setEditSequenceId('')
      setTimelineRevisionId('')
      setTimelineClipId('')
    }
  }, [mediaId, parentRequestId])
  useEffect(() => {
    if (!parentRequestId) setTargetReferenceId('')
  }, [parentRequestId, targetIdentityId])
  useEffect(() => {
    if (
      selectedFace?.observation.modality === 'video_face_track'
      && !parentRequestId
    ) {
      setSourceStartMs(String(selectedFace.observation.start_ms ?? 0))
      setSourceEndMs(String(selectedFace.observation.end_ms ?? 0))
    }
  }, [parentRequestId, selectedFace])
  const requestBody = () => ({
    source_observation_id: observationId,
    source_start_ms: isVideo && sourceStartMs !== '' ? Number(sourceStartMs) : null,
    source_end_ms: isVideo && sourceEndMs !== '' ? Number(sourceEndMs) : null,
    target_identity_id: targetIdentityId,
    target_reference_id: targetReferenceId,
    edit_sequence_id: editSequenceId || null,
    timeline_revision_id: timelineRevisionId || null,
    timeline_clip_id: timelineClipId || null,
    parameters: revisionParameters ?? {
      preserve_background: true,
      preserve_expression: true,
      disclosure_required: true,
    },
    use_context: { channel: 'review' },
    disclosure,
    parent_request_id: parentRequestId,
    revision_reason: revisionReason,
  })
  const preview = useMutation({
    mutationFn: () => api.post<FaceReplacementPreviewOut>(
      '/face-replacements/preview',
      requestBody(),
    ),
  })
  useEffect(() => {
    preview.reset()
  // Resetting is intentionally keyed only to material request fields.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [disclosure, editSequenceId, observationId, parentRequestId, revisionParameters, revisionReason, sourceEndMs, sourceStartMs, targetIdentityId, targetReferenceId, timelineClipId, timelineRevisionId])
  const create = useMutation({
    mutationFn: () => api.post<FaceReplacementOut>('/face-replacements', requestBody()),
    onSuccess: () => {
      showToast('ok', 'Face replacement request created')
      void queryClient.invalidateQueries({ queryKey: ['face-replacements', projectId] })
      preview.reset()
      setParentRequestId(null)
      setRevisionReason('')
      setRevisionParameters(null)
    },
  })
  const execute = useMutation({
    mutationFn: (requestId: string) => api.post<JobOut>(`/face-replacements/${requestId}/execute`, {}),
    onSuccess: () => {
      showToast('info', 'Face replacement queued')
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['face-replacements', projectId] })
    },
  })
  const visualMedia = (media.data ?? []).filter(
    (row) => row.kind === 'image' || row.kind === 'video' || row.kind === 'compound',
  )
  const targetReferences = (references.data ?? []).filter(
    (row) => row.status === 'active' && row.modality === 'photo_face',
  )

  if (!projectId) return <ErrorNote error="Project not found." />
  return (
    <div className="mx-auto max-w-7xl">
      <PageHeader
        title="Face replacement · Coming soon"
        sub={`The workflow is built, but no production provider is enabled for ${project?.name ?? 'this project'}.`}
      />
      {!replacementAvailable ? (
        <div className="mb-5 rounded-xl border border-violet-400/30 bg-violet-400/5 p-5">
          <div className="text-sm font-semibold text-violet-200">Coming soon</div>
          <p className="mt-1 max-w-3xl text-sm leading-relaxed text-zinc-400">
            Request preparation, preview, review and provenance are in place. Generation
            stays disabled until a real photo/video provider passes quality, bias,
            spoofing, safety and provenance evaluation. Existing records remain available
            at right.
          </p>
        </div>
      ) : null}
      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_420px]">
        <section>
          <SectionTitle>{parentRequestId ? 'Corrective replacement revision' : 'Replacement request'}</SectionTitle>
          <form
            className="card space-y-4 p-5"
            onSubmit={(event) => {
              event.preventDefault()
              create.mutate()
            }}
          >
            <fieldset className="space-y-4" disabled={!replacementAvailable}>
            <div className="grid gap-3 md:grid-cols-2">
              <label>
                <span className="label">Source photo or video</span>
                <select className="input" value={mediaId} onChange={(event) => setMediaId(event.target.value)}>
                  <option value="">Select analyzed visual media…</option>
                  {visualMedia.map((row) => <option key={row.id} value={row.id}>{row.display_name} · {row.kind}</option>)}
                </select>
              </label>
              <label>
                <span className="label">{isVideo ? 'Source face track' : 'Source face observation'}</span>
                <select className="input" value={observationId} onChange={(event) => setObservationId(event.target.value)} disabled={!mediaId}>
                  <option value="">Select {isVideo ? 'track' : 'face'}…</option>
                  {(faces.data ?? []).map((face, index) => (
                    <option key={face.observation.id} value={face.observation.id}>
                      {face.assigned_display_name ?? `${isVideo ? 'Track' : 'Face'} ${index + 1}`} · {shortId(face.observation.id)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span className="label">Target identity</span>
                <select className="input" value={targetIdentityId} onChange={(event) => setTargetIdentityId(event.target.value)}>
                  <option value="">Select target identity…</option>
                  {(identities.data?.items ?? []).filter((identity) => identity.status === 'active').map((identity) => (
                    <option key={identity.id} value={identity.id}>{identity.display_name}</option>
                  ))}
                </select>
              </label>
              <label>
                <span className="label">Photo reference</span>
                <select className="input" value={targetReferenceId} onChange={(event) => setTargetReferenceId(event.target.value)} disabled={!targetIdentityId}>
                  <option value="">Select reference…</option>
                  {targetReferences.map((reference) => (
                    <option key={reference.id} value={reference.id}>
                      {Math.round((reference.quality_score ?? 0) * 100)}% quality · {shortId(reference.id)}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {isVideo && selectedFace ? (
              <div className="rounded border border-cyan-400/20 bg-cyan-400/5 p-3">
                <div className="text-sm font-semibold text-cyan-200">Track and source-time scope</div>
                <p className="mt-1 text-xs text-zinc-500">
                  The generated candidate is masked back onto this track only. Studio remuxes the selected source audio unchanged.
                </p>
                <div className="mt-3 grid gap-3 sm:grid-cols-2">
                  <label>
                    <span className="label">Start (milliseconds)</span>
                    <input
                      className="input"
                      min={selectedFace.observation.start_ms ?? 0}
                      max={(selectedFace.observation.end_ms ?? 1) - 1}
                      type="number"
                      value={sourceStartMs}
                      onChange={(event) => setSourceStartMs(event.target.value)}
                    />
                  </label>
                  <label>
                    <span className="label">End (milliseconds)</span>
                    <input
                      className="input"
                      min={(selectedFace.observation.start_ms ?? 0) + 1}
                      max={selectedFace.observation.end_ms ?? undefined}
                      type="number"
                      value={sourceEndMs}
                      onChange={(event) => setSourceEndMs(event.target.value)}
                    />
                  </label>
                </div>
                <div className="mt-4 grid gap-3 sm:grid-cols-2">
                  <label>
                    <span className="label">Optional editor project</span>
                    <select
                      className="input"
                      value={editProjectId}
                      onChange={(event) => {
                        setEditProjectId(event.target.value)
                        setEditSequenceId('')
                        setTimelineRevisionId('')
                        setTimelineClipId('')
                      }}
                    >
                      <option value="">Track-bounded media output only</option>
                      {(editProjects.data ?? []).map((row) => (
                        <option key={row.id} value={row.id}>{row.name}</option>
                      ))}
                    </select>
                  </label>
                  <label>
                    <span className="label">Immutable sequence clip</span>
                    <select
                      className="input"
                      disabled={!editProjectId}
                      value={editSequenceId && timelineRevisionId && timelineClipId ? `${editSequenceId}|${timelineRevisionId}|${timelineClipId}` : ''}
                      onChange={(event) => {
                        const [sequenceId, revisionId, clipId] = event.target.value.split('|')
                        setEditSequenceId(sequenceId ?? '')
                        setTimelineRevisionId(revisionId ?? '')
                        setTimelineClipId(clipId ?? '')
                      }}
                    >
                      <option value="">Do not apply to a sequence</option>
                      {editorClipOptions.map((option) => (
                        <option key={option.value} value={option.value}>{option.label}</option>
                      ))}
                    </select>
                  </label>
                </div>
                {editSequenceId && !editProjectId ? (
                  <p className="mt-2 text-xs text-violet-300">Corrective revision retains its previous editor binding.</p>
                ) : null}
              </div>
            ) : null}
            <label className="block">
              <span className="label">Required synthetic-media disclosure</span>
              <textarea className="input min-h-24 resize-y" value={disclosure} onChange={(event) => setDisclosure(event.target.value)} minLength={10} maxLength={4000} required />
            </label>
            {parentRequestId ? (
              <div className="rounded border border-violet-400/30 bg-violet-400/5 p-3">
                <div className="flex items-center justify-between gap-3">
                  <span className="text-sm font-semibold text-violet-200">Linked corrective generation</span>
                  <button
                    className="btn"
                    type="button"
                    onClick={() => {
                      setParentRequestId(null)
                      setRevisionReason('')
                      setRevisionParameters(null)
                    }}
                  >
                    Cancel revision
                  </button>
                </div>
                <div className="mt-1 text-xs text-zinc-500">Parent request {shortId(parentRequestId)} remains immutable.</div>
                <label className="mt-3 block">
                  <span className="label">Correction requested</span>
                  <textarea
                    className="input min-h-20 resize-y"
                    maxLength={2000}
                    minLength={10}
                    required
                    value={revisionReason}
                    onChange={(event) => setRevisionReason(event.target.value)}
                    placeholder="Describe the artifact, identity mismatch, or other correction this revision must address."
                  />
                </label>
              </div>
            ) : null}
            <div className="rounded border border-amber-400/20 bg-amber-400/5 p-3 text-xs leading-relaxed text-amber-200/80">
              Submission takes a cryptographic fingerprint of the exact source, target,
              region, parameters, use and disclosure. Any material change creates a new
              revision.
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                className="btn"
                type="button"
                disabled={!observationId || !targetIdentityId || !targetReferenceId || !validSourceScope || (parentRequestId !== null && revisionReason.trim().length < 10) || preview.isPending}
                onClick={() => preview.mutate()}
              >
                {preview.isPending ? 'Checking…' : 'Preview impact'}
              </button>
              <button className="btn btn-accent" disabled={!preview.data?.eligible || create.isPending}>
              {create.isPending ? 'Submitting…' : 'Create request'}
              </button>
            </div>
            {preview.isError ? <ErrorNote error={preview.error} /> : null}
            {preview.data ? (
              <div className={`rounded border p-4 ${preview.data.eligible ? 'border-emerald-400/30 bg-emerald-400/5' : 'border-red-400/30 bg-red-400/5'}`}>
                <div className="flex items-center justify-between gap-3">
                  <span className={`text-sm font-semibold ${preview.data.eligible ? 'text-emerald-300' : 'text-red-300'}`}>
                    {preview.data.eligible ? 'Ready to create' : 'Submission blocked'}
                  </span>
                  <span className="mono text-[10px] text-zinc-600" title={preview.data.input_hash}>
                    {preview.data.input_hash.slice(0, 16)}
                  </span>
                </div>
                <div className="mt-3 grid gap-3 sm:grid-cols-2">
                  {preview.data.source_crop_asset_id ? (
                    <div><div className="label">Source evidence</div><img className="max-h-48 rounded bg-black object-contain" src={`${API_BASE}/assets/${preview.data.source_crop_asset_id}/download?inline=true`} alt="Source face evidence" /></div>
                  ) : null}
                  <div><div className="label">Target: {preview.data.target_display_name}</div><img className="max-h-48 rounded bg-black object-contain" src={`${API_BASE}/assets/${preview.data.target_reference_asset_id}/download?inline=true`} alt="Target reference" /></div>
                </div>
                <div className="mt-3 space-y-1 text-xs">
                  <div className="flex justify-between gap-3"><span className="text-zinc-400">Evaluated provider</span><span className={preview.data.provider ? 'text-emerald-300' : 'text-red-300'}>{preview.data.provider ? `${preview.data.provider.id} @ ${preview.data.provider.version}` : 'unavailable'}</span></div>
                  <div className="flex justify-between gap-3">
                    <span className="text-zinc-400">Source scope</span>
                    <span className="text-cyan-300">
                      {preview.data.source_modality === 'video_face_track'
                        ? `${preview.data.source_start_ms}–${preview.data.source_end_ms} ms · tracked regions only`
                        : 'single photo region'}
                    </span>
                  </div>
                  {preview.data.edit_sequence_id ? (
                    <div className="flex justify-between gap-3"><span className="text-zinc-400">Editor binding</span><span className="text-violet-300">immutable clip {shortId(preview.data.timeline_clip_id ?? '')}</span></div>
                  ) : null}
                </div>
                {preview.data.blockers.length ? <ul className="mt-3 list-disc space-y-1 pl-5 text-xs text-red-300">{preview.data.blockers.map((item) => <li key={item}>{item}</li>)}</ul> : null}
                {preview.data.warnings.length ? <ul className="mt-3 list-disc space-y-1 pl-5 text-xs text-amber-200/80">{preview.data.warnings.map((item) => <li key={item}>{item}</li>)}</ul> : null}
              </div>
            ) : null}
            {create.isError ? <ErrorNote error={create.error} /> : null}
            </fieldset>
          </form>
        </section>
        <aside>
          <SectionTitle>Requests</SectionTitle>
          {requests.isLoading ? <Loading /> : null}
          {requests.isError ? <ErrorNote error={requests.error} /> : null}
          <div className="space-y-3">
            {(requests.data ?? []).map((request) => (
              <article className="card p-4" key={request.id}>
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="text-sm font-semibold text-zinc-200">Request {shortId(request.id)} · revision {request.revision_number}</div>
                    <div className="mt-1 text-[11px] text-zinc-500">{formatDate(request.created_at)}</div>
                    <div className="mt-1 text-[10px] uppercase tracking-wide text-cyan-300">
                      {request.source_modality === 'video_face_track'
                        ? `video track · ${request.source_start_ms}–${request.source_end_ms} ms`
                        : 'photo region'}
                    </div>
                    {request.parent_request_id ? (
                      <div className="mt-1 text-[10px] text-violet-300">Corrects {shortId(request.parent_request_id)}</div>
                    ) : null}
                  </div>
                  <span className={`rounded border px-1.5 py-0.5 text-[10px] uppercase ${request.status === 'succeeded' ? 'border-emerald-400/30 text-emerald-300' : request.status === 'failed' ? 'border-red-400/30 text-red-300' : 'border-amber-400/30 text-amber-300'}`}>{request.status.replace('_', ' ')}</span>
                </div>
                <p className="mt-3 text-xs text-zinc-500">{request.disclosure}</p>
                {request.preview_asset_id ? (
                  <div className="mt-3 overflow-hidden rounded border border-amber-400/20 bg-black">
                    {request.source_modality === 'video_face_track' ? (
                      <video
                        className="max-h-64 w-full object-contain"
                        controls
                        preload="metadata"
                        src={`${API_BASE}/assets/${request.preview_asset_id}/download?inline=true`}
                      />
                    ) : (
                      <img
                        className="max-h-64 w-full object-contain"
                        src={`${API_BASE}/assets/${request.preview_asset_id}/download?inline=true`}
                        alt="Restricted visibly disclosed synthetic review preview"
                      />
                    )}
                    <div className="border-t border-amber-400/20 px-3 py-2 text-[10px] uppercase tracking-wide text-amber-300">
                      Restricted visibly disclosed synthetic {request.source_modality === 'video_face_track' ? 'video' : 'preview'}
                    </div>
                  </div>
                ) : null}
                {request.edit_sequence_id ? (
                  <div className={`mt-2 text-[11px] ${request.editor_integration_status === 'applied' ? 'text-emerald-300' : request.editor_integration_status === 'rebase_required' ? 'text-red-300' : 'text-amber-300'}`}>
                    Editor: {request.editor_integration_status.replaceAll('_', ' ')}
                    {request.integrated_timeline_revision_id ? ` · revision ${shortId(request.integrated_timeline_revision_id)}` : ''}
                  </div>
                ) : null}
                <div className="mt-3 flex flex-wrap gap-2">
                  {request.status === 'ready' ? (
                    <button className="btn btn-accent" type="button" disabled={!replacementAvailable || execute.isPending} onClick={() => execute.mutate(request.id)}>Run provider</button>
                  ) : null}
                  {request.output_asset_id ? (
                    <a className="btn" href={`${API_BASE}/assets/${request.output_asset_id}/download`} download>Download output</a>
                  ) : null}
                  {request.preview_asset_id ? (
                    <a className="btn" href={`${API_BASE}/assets/${request.preview_asset_id}/download`} download>Download disclosed preview</a>
                  ) : null}
                  {request.review_thread_id ? (
                    <Link className="btn btn-accent" to={`/projects/${projectId}/reviews?review=${request.review_thread_id}`}>Post-generation QA</Link>
                  ) : null}
                  {request.status === 'succeeded' ? (
                    <button
                      className="btn"
                      type="button"
                      disabled={!replacementAvailable}
                      onClick={() => {
                        const seed = typeof request.parameters.seed === 'number'
                          ? request.parameters.seed + 1
                          : Date.now() % 2147483647
                        setParentRequestId(request.id)
                        setMediaId(request.media_file_id)
                        setObservationId(request.source_observation_id)
                        setTargetIdentityId(request.target_identity_id)
                        setTargetReferenceId(request.target_reference_id)
                        setDisclosure(request.disclosure)
                        setRevisionParameters({ ...request.parameters, seed })
                        setSourceStartMs(request.source_start_ms === null ? '' : String(request.source_start_ms))
                        setSourceEndMs(request.source_end_ms === null ? '' : String(request.source_end_ms))
                        setEditProjectId('')
                        setEditSequenceId(request.edit_sequence_id ?? '')
                        setTimelineRevisionId(request.integrated_timeline_revision_id ?? request.timeline_revision_id ?? '')
                        setTimelineClipId(request.timeline_clip_id ?? '')
                        setRevisionReason('')
                        window.scrollTo({ top: 0, behavior: 'smooth' })
                      }}
                    >
                      Draft corrective revision
                    </button>
                  ) : null}
                </div>
                {request.error ? <p className="mt-2 text-xs text-red-300">{request.error}</p> : null}
              </article>
            ))}
          </div>
          {!requests.isLoading && !(requests.data ?? []).length ? <Empty>No replacement requests.</Empty> : null}
        </aside>
      </div>
    </div>
  )
}
