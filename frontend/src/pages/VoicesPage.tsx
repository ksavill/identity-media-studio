import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { API_BASE, api } from '../lib/api'
import type {
  GlobalSpeakerOut, JobOut, RvcStatusOut, UserOut, VoiceProfileCreate, VoiceProfileOut,
  VoiceTrainingDataOut, VoiceTrainingSampleOut, VoiceTrainingSelection,
} from '../lib/api'
import { useProjectScope } from '../lib/projectScope'
import { formatDate, msToClock } from '../lib/format'
import { AuditionButton } from '../components/AuditionButton'
import { StatusChip } from '../components/StatusChip'
import { Empty, ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { ConfirmDialog, DialogFrame } from '../components/Dialog'
import { showToast } from '../lib/toast'

/** Which conversion paths a profile supports. RVC profiles power renders, Voice Lab and Realtime. */
function EngineBadge({ profile }: { profile: VoiceProfileOut }) {
  if (['rvc-native', 'rvc-applio'].includes(profile.engine_id ?? '')) {
    return (
      <span
        className="rounded-sm border border-violet-400/30 bg-violet-400/10 px-1.5 py-0.5 text-[10px] font-semibold text-violet-300 uppercase"
        title="Trained RVC model — usable in renders, Voice Lab and Realtime"
      >
        RVC
      </span>
    )
  }
  return (
    <span
      className="rounded-sm border border-edge bg-ink px-1.5 py-0.5 text-[10px] font-semibold text-zinc-500 uppercase"
      title="Reference-only profile — train an RVC model to use it in Voice Lab and Realtime"
    >
      Reference
    </span>
  )
}

function metric(sample: VoiceTrainingSampleOut, key: string): string {
  const value = sample.metrics[key]
  return typeof value === 'number' ? String(value) : '—'
}

const GRADE_TONE: Record<VoiceTrainingSampleOut['quality_grade'], string> = {
  excellent: 'border-emerald-400/30 bg-emerald-400/10 text-emerald-300',
  good: 'border-sky-400/30 bg-sky-400/10 text-sky-300',
  fair: 'border-amber-400/30 bg-amber-400/10 text-amber-300',
  poor: 'border-red-400/30 bg-red-400/10 text-red-300',
}

/** Score, audition and explicitly curate the exact evidence used by training. */
function TrainingDataDialog({
  profile,
  onClose,
}: {
  profile: VoiceProfileOut | null
  onClose(): void
}) {
  const queryClient = useQueryClient()
  const [notes, setNotes] = useState<Record<string, string>>({})
  const data = useQuery({
    queryKey: ['voice-training-data', profile?.id],
    queryFn: () => api.get<VoiceTrainingDataOut>(`/voice-profiles/${profile!.id}/training-data`),
    enabled: !!profile,
    refetchInterval: profile ? 5_000 : false,
  })

  const scan = useMutation({
    mutationFn: () => api.post<JobOut>(`/voice-profiles/${profile!.id}/training-data/scan`),
    onSuccess: () => {
      showToast('info', `Quality scoring queued for ${profile?.name}`)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
  })
  const curate = useMutation({
    mutationFn: ({
      sample,
      selection,
    }: {
      sample: VoiceTrainingSampleOut
      selection: VoiceTrainingSelection
    }) => api.patch<VoiceTrainingSampleOut>(
      `/voice-profiles/${profile!.id}/training-data/${sample.id}`,
      { selection, note: notes[sample.id] ?? sample.curation_note },
    ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['voice-training-data', profile?.id] })
    },
  })
  const buildReference = useMutation({
    mutationFn: () =>
      api.post<JobOut>(`/voice-profiles/${profile!.id}/training-data/reference`),
    onSuccess: () => {
      showToast('info', `Curated reference queued for ${profile?.name}`)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
  })
  const train = useMutation({
    mutationFn: () =>
      api.post<JobOut>(`/voice-profiles/${profile!.id}/train`, {
        global_speaker_id: profile!.global_speaker_id,
        params: {},
      }),
    onSuccess: () => {
      showToast('info', `RVC training queued for ${profile?.name} (~30–60 min)`)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['voice-profiles'] })
      onClose()
    },
  })
  const summary = data.data?.summary

  return (
    <DialogFrame
      open={!!profile}
      title="Curate voice training data"
      description={
        <>Optional — training uses the recommended clips automatically. Audition the samples for{' '}
        <span className="font-medium text-zinc-300">{profile?.name}</span> and override any
        include/exclude choice only if something sounds off; your choices win over the
        recommendations.</>
      }
      onCancel={train.isPending || buildReference.isPending ? () => undefined : onClose}
    >
      <div className="max-h-[72vh] overflow-y-auto px-5 py-4">
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <button
            type="button"
            className="btn"
            disabled={scan.isPending || !profile?.global_speaker_id}
            onClick={() => scan.mutate()}
          >
            {scan.isPending ? 'Queuing…' : summary?.candidate_count ? 'Rescore current evidence' : 'Score candidates'}
          </button>
          <span className="text-[11px] text-zinc-600">
            Advisory signal quality only—not identity, liveness, or demographic evidence.
          </span>
        </div>
        {data.isLoading ? <Loading /> : data.isError ? <ErrorNote error={data.error} /> : null}
        {summary ? (
          <div className="mb-4 grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
            <div className="rounded border border-edge bg-ink/40 p-2"><div className="text-zinc-600">Candidates</div><div className="mt-1 text-lg text-zinc-200">{summary.candidate_count}</div></div>
            <div className="rounded border border-edge bg-ink/40 p-2"><div className="text-zinc-600">Selected</div><div className="mt-1 text-lg text-zinc-200">{summary.selected_count}</div></div>
            <div className="rounded border border-edge bg-ink/40 p-2"><div className="text-zinc-600">Duration</div><div className="mt-1 text-lg text-zinc-200">{summary.selected_seconds.toFixed(1)}s</div></div>
            <div className="rounded border border-edge bg-ink/40 p-2"><div className="text-zinc-600">Mean quality</div><div className="mt-1 text-lg text-zinc-200">{summary.average_selected_score == null ? '—' : `${Math.round(summary.average_selected_score * 100)}%`}</div></div>
          </div>
        ) : null}
        {(data.data?.samples ?? []).length === 0 && !data.isLoading ? (
          <Empty>Run scoring to create a reviewable candidate set from current speaker evidence.</Empty>
        ) : (
          <div className="space-y-2">
            {(data.data?.samples ?? []).map((sample) => (
              <div key={sample.id} className={`rounded border p-3 ${sample.selected ? 'border-violet-400/30 bg-violet-400/5' : 'border-edge bg-ink/30'}`}>
                <div className="flex flex-wrap items-center gap-2">
                  {sample.media_file_id ? (
                    <AuditionButton
                      sample={{
                        media_file_id: sample.media_file_id,
                        start_ms: sample.start_ms,
                        end_ms: sample.end_ms,
                        speaker_label: sample.speaker_label,
                        media_name: sample.media_name,
                      }}
                      title="Audition this exact training range"
                    />
                  ) : null}
                  <span className="min-w-0 flex-1 truncate text-xs text-zinc-300" title={sample.media_name ?? ''}>
                    {sample.media_name ?? 'Unavailable source'} · {(sample.start_ms / 1000).toFixed(1)}–{(sample.end_ms / 1000).toFixed(1)}s
                  </span>
                  <span className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase ${GRADE_TONE[sample.quality_grade]}`}>
                    {sample.quality_grade} {Math.round(sample.quality_score * 100)}%
                  </span>
                  <select
                    className="input w-32 py-1 text-xs"
                    aria-label={`Curation for ${sample.media_name ?? sample.id}`}
                    value={sample.selection}
                    disabled={curate.isPending && curate.variables?.sample.id === sample.id}
                    onChange={(event) => curate.mutate({
                      sample,
                      selection: event.target.value as VoiceTrainingSelection,
                    })}
                  >
                    <option value="auto">Auto {sample.recommended ? '(use)' : '(skip)'}</option>
                    <option value="included" disabled={!sample.eligible}>Include</option>
                    <option value="excluded">Exclude</option>
                  </select>
                </div>
                <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-zinc-600">
                  <span>RMS {metric(sample, 'rms_dbfs')} dBFS</span>
                  <span>SNR proxy {metric(sample, 'snr_proxy_db')} dB</span>
                  <span>silence {typeof sample.metrics.silence_fraction === 'number' ? `${Math.round(sample.metrics.silence_fraction * 100)}%` : '—'}</span>
                  <span>clip {typeof sample.metrics.clipping_fraction === 'number' ? `${(sample.metrics.clipping_fraction * 100).toFixed(2)}%` : '—'}</span>
                  {sample.channel_index != null ? <span>channel {sample.channel_index + 1}</span> : null}
                </div>
                {sample.warnings.length ? (
                  <div className="mt-1 text-[10px] text-amber-300">{sample.warnings.join(' · ').replaceAll('_', ' ')}</div>
                ) : null}
                <input
                  className="input mt-2 py-1 text-xs"
                  maxLength={2_000}
                  value={notes[sample.id] ?? sample.curation_note}
                  placeholder="Optional curation note (saved with the next selection change)"
                  onChange={(event) => setNotes((current) => ({ ...current, [sample.id]: event.target.value }))}
                />
              </div>
            ))}
          </div>
        )}
        {scan.isError ? <div className="mt-3"><ErrorNote error={scan.error} /></div> : null}
        {curate.isError ? <div className="mt-3"><ErrorNote error={curate.error} /></div> : null}
        {buildReference.isError ? <div className="mt-3"><ErrorNote error={buildReference.error} /></div> : null}
        {train.isError ? <div className="mt-3"><ErrorNote error={train.error} /></div> : null}
      </div>
      <div className="flex flex-wrap justify-end gap-2 border-t border-edge px-5 py-4">
        <button type="button" className="btn" disabled={train.isPending || buildReference.isPending} onClick={onClose}>Close</button>
        <button
          type="button"
          className="btn"
          disabled={!summary?.ready_for_reference || buildReference.isPending || train.isPending}
          onClick={() => buildReference.mutate()}
        >
          {buildReference.isPending ? 'Queuing…' : 'Build curated reference'}
        </button>
        <button
          type="button"
          className="btn btn-accent"
          disabled={!summary?.ready_to_train || train.isPending || buildReference.isPending}
          onClick={() => train.mutate()}
        >
          {train.isPending ? 'Queuing…' : 'Queue RVC training'}
        </button>
      </div>
    </DialogFrame>
  )
}

function ReferenceUpload({ profile }: { profile: VoiceProfileOut }) {
  const queryClient = useQueryClient()
  const inputRef = useRef<HTMLInputElement>(null)

  const upload = useMutation({
    mutationFn: (file: File) => api.upload<VoiceProfileOut>(`/voice-profiles/${profile.id}/reference`, file),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['voice-profiles'] }),
  })

  return (
    <span className="inline-flex items-center gap-2">
      <input
        ref={inputRef}
        type="file"
        accept="audio/*,.wav,.mp3,.flac,.m4a,.ogg"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0]
          if (file) upload.mutate(file)
          e.target.value = ''
        }}
      />
      <button
        type="button"
        className="btn btn-accent"
        disabled={upload.isPending}
        onClick={() => inputRef.current?.click()}
      >
        {upload.isPending ? 'Uploading…' : 'Upload reference'}
      </button>
      {upload.isError ? <span className="text-[11px] text-red-300">{(upload.error as Error).message}</span> : null}
    </span>
  )
}

function RvcImportPanel() {
  const queryClient = useQueryClient()
  const modelInput = useRef<HTMLInputElement>(null)
  const indexInput = useRef<HTMLInputElement>(null)
  const [modelFile, setModelFile] = useState<File | null>(null)
  const [indexFile, setIndexFile] = useState<File | null>(null)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const status = useQuery({
    queryKey: ['rvc-status'],
    queryFn: () => api.get<RvcStatusOut>('/rvc/status'),
  })
  const importModel = useMutation({
    mutationFn: () => {
      const body = new FormData()
      body.append('model', modelFile as File)
      if (indexFile) body.append('index', indexFile)
      body.append('name', name.trim())
      body.append('description', description.trim())
      return api.postForm<VoiceProfileOut>('/rvc/models', body)
    },
    onSuccess: () => {
      setModelFile(null)
      setIndexFile(null)
      setName('')
      setDescription('')
      if (modelInput.current) modelInput.current.value = ''
      if (indexInput.current) indexInput.current.value = ''
      void queryClient.invalidateQueries({ queryKey: ['voice-profiles'] })
    },
  })
  const canUpload = Boolean(
    status.data?.runtime.installed
      && modelFile
      && name.trim(),
  )

  return (
    <section className="mb-7">
      <SectionTitle>Upload RVC model</SectionTitle>
      <div className="card px-4 py-4">
        {status.isLoading ? <Loading /> : status.isError ? <ErrorNote error={status.error} /> : (
          <>
            <div className="mb-3 flex flex-wrap gap-2 text-xs">
              <span className={`rounded border px-2 py-1 ${status.data?.runtime.installed ? 'border-emerald-500/30 bg-emerald-500/5 text-emerald-300' : 'border-amber-500/30 bg-amber-500/5 text-amber-300'}`}>
                Studio managed RVC · {status.data?.runtime.installed ? 'offline + realtime ready' : 'setup required'}
              </span>
            </div>
            {!status.data?.runtime.installed ? (
              <p className="mb-3 text-xs text-amber-300">
                Rebuild the complete Docker image to restore the bundled RVC runtime. Missing: {status.data?.runtime.missing.join(', ')}
              </p>
            ) : null}
            <p className="mb-3 text-xs text-zinc-500">
              Choose an RVC inference weight and, optionally, its FAISS retrieval index.
              Files are validated and copied directly into Studio storage; no server directory
              or external RVC installation is referenced.
            </p>
            <form className="grid gap-3 md:grid-cols-2" onSubmit={(e) => {
              e.preventDefault()
              if (canUpload) importModel.mutate()
            }}>
                <label><span className="label">Inference weight (.pth)</span><input ref={modelInput} className="input mt-1 w-full" type="file" accept=".pth" onChange={(e) => {
                  const file = e.target.files?.[0] ?? null
                  setModelFile(file)
                  if (file && !name.trim()) setName(file.name.replace(/\.pth$/i, ''))
                }} /></label>
                <label><span className="label">Retrieval index (.index, optional)</span><input ref={indexInput} className="input mt-1 w-full" type="file" accept=".index" onChange={(e) => setIndexFile(e.target.files?.[0] ?? null)} /></label>
                <label><span className="label">Profile name</span><input className="input mt-1 w-full" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} placeholder="voice name" /></label>
                <label><span className="label">Description</span><input className="input mt-1 w-full" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="optional notes" /></label>
                <div className="md:col-span-2"><button className="btn btn-accent" type="submit" disabled={!canUpload || importModel.isPending}>
                  {importModel.isPending ? 'Uploading and validating…' : 'Upload as ready RVC profile'}
                </button></div>
                {importModel.isError ? <div className="md:col-span-2"><ErrorNote error={importModel.error} /></div> : null}
            </form>
          </>
        )}
      </div>
    </section>
  )
}

/**
 * The recommended way to make a voice: pick a person the workspace already
 * heard, and enroll their best speech as the profile reference. Mirrors the
 * Speaker registry's "Promote to voice profile" without leaving this page.
 */
function CreateFromSpeakerForm({
  onCreated,
  onCancel,
}: {
  onCreated(profile: VoiceProfileOut, reviewFirst: boolean): void
  onCancel(): void
}) {
  const [search, setSearch] = useState('')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [profileName, setProfileName] = useState('')
  const [reviewFirst, setReviewFirst] = useState(false)

  const speakers = useQuery({
    queryKey: ['global-speakers'],
    queryFn: () => api.get<GlobalSpeakerOut[]>('/global-speakers'),
  })

  const matches = (speakers.data ?? [])
    .filter((speaker) => speaker.name.toLowerCase().includes(search.trim().toLowerCase()))
    .sort((a, b) => b.speech_ms - a.speech_ms)
  const selected = matches.find((speaker) => speaker.id === selectedId)
    ?? (speakers.data ?? []).find((speaker) => speaker.id === selectedId)
    ?? null

  const choose = (speaker: GlobalSpeakerOut) => {
    setSelectedId(speaker.id)
    setProfileName(`${speaker.name} voice`)
  }

  const create = useMutation({
    mutationFn: async () => {
      if (!selected) throw new Error('Select a person first.')
      const profile = await api.post<VoiceProfileOut>('/voice-profiles/from-speaker', {
        global_speaker_id: selected.id,
        name: profileName.trim(),
        description: `Enrolled from workspace speaker "${selected.name}"`,
      })
      // Default is fully automatic: scoring chains into GPU training on the
      // recommended clips. "Review first" holds training for manual curation.
      await api.post(`/voice-profiles/${profile.id}/training-data/scan`, { then_train: !reviewFirst })
      return profile
    },
    onSuccess: (profile) => onCreated(profile, reviewFirst),
  })

  return (
    <form
      className="card mb-6 px-4 py-3"
      onSubmit={(event) => {
        event.preventDefault()
        if (selected && profileName.trim()) create.mutate()
      }}
    >
      <p className="mb-3 text-xs text-zinc-500">
        Pick someone the workspace has already heard. Their clearest speech becomes the profile's
        reference, and you can then curate exactly which clips train the model. People appear here
        once their speakers are named in the{' '}
        <Link to="/speakers" className="text-violet-300 hover:underline">Speaker registry</Link>.
      </p>
      {speakers.isLoading ? <Loading /> : speakers.isError ? <ErrorNote error={speakers.error} /> : (
        <>
          <input
            className="input mb-2"
            value={search}
            placeholder="Search people…"
            aria-label="Search people"
            onChange={(event) => setSearch(event.target.value)}
          />
          <div className="mb-3 max-h-56 space-y-1 overflow-y-auto">
            {matches.map((speaker) => {
              const enough = speaker.speech_ms >= 20_000
              return (
                <button
                  key={speaker.id}
                  type="button"
                  aria-pressed={selectedId === speaker.id}
                  className={`flex w-full items-center gap-2.5 rounded-md border px-3 py-2 text-left ${
                    selectedId === speaker.id
                      ? 'border-violet-400/50 bg-violet-400/10'
                      : 'border-edge bg-panel hover:border-zinc-600'
                  }`}
                  onClick={() => choose(speaker)}
                >
                  <span className="h-2.5 w-2.5 shrink-0 rounded-full border border-black/20" style={{ backgroundColor: speaker.color ?? '#71717a' }} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm text-zinc-200">{speaker.name}</span>
                    <span className="block text-[11px] text-zinc-500">
                      {msToClock(speaker.speech_ms)} of speech · {speaker.file_count} file{speaker.file_count === 1 ? '' : 's'}
                      {speaker.voice_profiles.length ? ' · already has a voice' : enough ? '' : ' · may be too short to train'}
                    </span>
                  </span>
                </button>
              )
            })}
            {matches.length === 0 ? (
              <Empty>
                No named people yet. Name speakers in the{' '}
                <Link to="/speakers" className="text-violet-300 hover:underline">Speaker registry</Link> first.
              </Empty>
            ) : null}
          </div>
          {selected ? (
            <>
              <label className="block">
                <span className="text-xs text-zinc-500">Voice name</span>
                <input
                  className="input mt-0.5 w-full max-w-sm"
                  value={profileName}
                  onChange={(event) => setProfileName(event.target.value)}
                />
              </label>
              <label className="mt-3 flex items-start gap-2 rounded-md border border-edge bg-ink/40 px-3 py-2.5 text-xs text-zinc-400">
                <input type="checkbox" className="mt-0.5" checked={reviewFirst} onChange={(event) => setReviewFirst(event.target.checked)} />
                <span>
                  <span className="block text-zinc-300">Review clips before training</span>
                  <span className="block text-[11px] text-zinc-600">
                    Otherwise Studio trains automatically on its recommended clips — you can still
                    refine and retrain later.
                  </span>
                </span>
              </label>
              {selected.speech_ms < 20_000 ? (
                <div className="mt-3 rounded-md border border-amber-400/25 bg-amber-400/10 px-3 py-2 text-[11px] text-amber-200">
                  {selected.name} has {msToClock(selected.speech_ms)} of speech. Training needs at least
                  20 seconds of usable audio, so it may not start automatically — add more of their
                  speech, then create the voice again.
                </div>
              ) : null}
            </>
          ) : null}
        </>
      )}
      {create.error ? <div className="mt-3"><ErrorNote error={create.error} /></div> : null}
      <div className="mt-3 flex gap-2">
        <button className="btn btn-accent" type="submit" disabled={!selected || !profileName.trim() || create.isPending}>
          {create.isPending ? 'Creating…' : 'Create voice'}
        </button>
        <button className="btn" type="button" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  )
}

export function VoicesPage({ user: _user }: { user: UserOut }) {
  const { projectId, project } = useProjectScope()
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [disableTarget, setDisableTarget] = useState<VoiceProfileOut | null>(null)
  const [curationTarget, setCurationTarget] = useState<VoiceProfileOut | null>(null)
  const [showCreate, setShowCreate] = useState(false)
  const [showImport, setShowImport] = useState(false)
  const [showFromSpeaker, setShowFromSpeaker] = useState(false)
  const [searchParams, setSearchParams] = useSearchParams()

  const profiles = useQuery({
    queryKey: ['voice-profiles'],
    queryFn: () => api.get<VoiceProfileOut[]>('/voice-profiles'),
  })

  useEffect(() => {
    const targetId = searchParams.get('curate')
    if (!targetId || !profiles.data) return
    const target = profiles.data.find((profile) => profile.id === targetId)
    if (!target) return
    setCurationTarget(target)
    const next = new URLSearchParams(searchParams)
    next.delete('curate')
    setSearchParams(next, { replace: true })
  }, [profiles.data, searchParams, setSearchParams])

  const enable = useMutation({
    mutationFn: (id: string) => api.post<VoiceProfileOut>(`/voice-profiles/${id}/enable`),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['voice-profiles'] }),
  })

  const create = useMutation({
    mutationFn: (body: VoiceProfileCreate) => api.post<VoiceProfileOut>('/voice-profiles', body),
    onSuccess: () => {
      setName('')
      setDescription('')
      void queryClient.invalidateQueries({ queryKey: ['voice-profiles'] })
    },
  })

  const disable = useMutation({
    mutationFn: (id: string) => api.del<void>(`/voice-profiles/${id}`),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['voice-profiles'] }),
  })

  const canSubmit = name.trim().length > 0

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        title={projectId ? 'Project voices' : 'Voice library'}
        sub={projectId
          ? <>Reusable voice profiles available to <Link to={`/projects/${projectId}`} className="text-violet-300 hover:underline">{project?.name ?? 'this project'}</Link>.</>
          : 'Create, import and manage reusable voice profiles for the workspace.'}
      />

      {projectId ? (
        <div className="card mb-6 flex flex-wrap items-center justify-between gap-3 border-violet-400/20 bg-violet-400/5 px-4 py-3">
          <div>
            <div className="text-sm font-medium text-zinc-200">Workspace voice catalog</div>
            <p className="mt-0.5 text-xs text-zinc-500">Voice models are reusable assets. Every ready profile below can be selected for this project's renders and realtime sessions.</p>
          </div>
          <Link to="/voices" className="btn">Manage global library</Link>
        </div>
      ) : <>
      <div className="mb-6 flex flex-wrap items-center gap-2">
        <button
          type="button"
          className="btn btn-accent"
          onClick={() => { setShowFromSpeaker((v) => !v); setShowCreate(false); setShowImport(false) }}
        >
          {showFromSpeaker ? 'Close' : 'Create voice from a person'}
        </button>
        <button
          type="button"
          className="btn"
          onClick={() => { setShowImport((v) => !v); setShowCreate(false); setShowFromSpeaker(false) }}
        >
          {showImport ? 'Close' : 'Import RVC model'}
        </button>
        <button
          type="button"
          className="btn"
          title="Creates an empty profile that needs a reference sample uploaded before it can be used"
          onClick={() => { setShowCreate((v) => !v); setShowImport(false); setShowFromSpeaker(false) }}
        >
          {showCreate ? 'Close' : 'Blank profile'}
        </button>
      </div>
      {showFromSpeaker ? (
        <CreateFromSpeakerForm
          onCancel={() => setShowFromSpeaker(false)}
          onCreated={(profile, reviewFirst) => {
            setShowFromSpeaker(false)
            void queryClient.invalidateQueries({ queryKey: ['voice-profiles'] })
            void queryClient.invalidateQueries({ queryKey: ['global-speakers'] })
            void queryClient.invalidateQueries({ queryKey: ['jobs'] })
            showToast('ok', reviewFirst
              ? `“${profile.name}” created — scoring clips; choose what trains, then queue training`
              : `“${profile.name}” queued — scoring clips, then training. Watch the jobs bar.`)
            // Reviewers land in curation; everyone else is done — training chains automatically.
            if (reviewFirst) setCurationTarget(profile)
          }}
        />
      ) : null}
      {showCreate ? <>
      <SectionTitle>New profile</SectionTitle>
      <form
        className="card mb-6 px-4 py-3"
        onSubmit={(e) => {
          e.preventDefault()
          if (!canSubmit) return
          create.mutate({
            name: name.trim(),
            description,
          })
        }}
      >
        <div className="flex flex-wrap gap-3">
          <div className="w-56">
            <label className="label" htmlFor="vp-name">
              Name
            </label>
            <input
              id="vp-name"
              className="input"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Narrator A"
            />
          </div>
          <div className="min-w-64 flex-1">
            <label className="label" htmlFor="vp-desc">
              Description
            </label>
            <input
              id="vp-desc"
              className="input"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="optional"
            />
          </div>
        </div>

        <div className="mt-3 flex items-center gap-3">
          <button type="submit" className="btn btn-accent" disabled={!canSubmit || create.isPending}>
            {create.isPending ? 'Creating…' : 'Create profile'}
          </button>
        </div>
        {create.isError ? (
          <div className="mt-3">
            <ErrorNote error={create.error} />
          </div>
        ) : null}
      </form>
      </> : null}

      {showImport ? <RvcImportPanel /> : null}
      </>}

      <SectionTitle>{projectId ? 'Available profiles' : 'Profiles'}</SectionTitle>
      {!projectId && disable.isError ? (
        <div className="mb-3">
          <ErrorNote error={disable.error} />
        </div>
      ) : null}
      {!projectId && enable.isError ? (
        <div className="mb-3">
          <ErrorNote error={enable.error} />
        </div>
      ) : null}
      {profiles.isLoading ? (
        <Loading />
      ) : profiles.isError ? (
        <ErrorNote error={profiles.error} />
      ) : (profiles.data ?? []).length === 0 ? (
        <Empty
          action={projectId ? undefined : (
            <button type="button" className="btn btn-accent" onClick={() => { setShowFromSpeaker(true); setShowCreate(false); setShowImport(false) }}>
              Create voice from a person
            </button>
          )}
        >
          {projectId
            ? 'No voice profiles in the workspace catalog yet.'
            : 'No voices yet. Build one from someone the workspace has already heard, or import an existing RVC model.'}
        </Empty>
      ) : (
        <div className="card overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr>
                <th scope="col" className="th">Name</th>
                <th scope="col" className="th">Status</th>
                <th scope="col" className="th">Engine</th>
                <th scope="col" className="th">Created</th>
                <th scope="col" className="th"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {(profiles.data ?? []).map((p) => (
                <tr
                  key={p.id}
                  className={`hover:bg-panel2/60 ${p.status === 'enrolling' ? 'bg-amber-400/5' : ''}`}
                >
                  <td className="td">
                    <div className="flex items-center gap-2">
                      {p.global_speaker_id ? (
                        <AuditionButton
                          samplePath={`/global-speakers/${p.global_speaker_id}/sample`}
                          title={`Play the source speaker of ${p.name}`}
                        />
                      ) : null}
                      <span className="font-medium text-zinc-200">{p.name}</span>
                    </div>
                    {p.description ? <div className="text-xs text-zinc-500">{p.description}</div> : null}
                    {p.global_speaker_id ? (
                      <Link
                        to={`/speakers?speaker=${p.global_speaker_id}`}
                        className="text-[11px] text-violet-300/80 hover:text-violet-300 hover:underline"
                      >
                        source speaker →
                      </Link>
                    ) : null}
                  </td>
                  <td className="td">
                    <StatusChip
                      status={p.status}
                      title={
                        p.status === 'enrolling'
                          ? 'Upload a reference sample to finish enrollment'
                          : undefined
                      }
                    />
                    {p.status === 'enrolling' ? (
                      <div className="mt-0.5 text-[10px] text-amber-300">needs a reference sample</div>
                    ) : null}
                  </td>
                  <td className="td">
                    <EngineBadge profile={p} />
                  </td>
                  <td className="td whitespace-nowrap text-zinc-500">{formatDate(p.created_at)}</td>
                  <td className="td text-right">
                    <span className="inline-flex items-center gap-2">
                      {!projectId && p.status === 'enrolling' ? <ReferenceUpload profile={p} /> : null}
                      {p.status === 'ready' && ['rvc-native', 'rvc-applio'].includes(p.engine_id ?? '') ? (
                        <>
                          <a
                            href={`${API_BASE}/voice-profiles/${p.id}/export`}
                            className="btn"
                            download
                            title="Download the RVC weight, optional index, metadata and checksums"
                          >
                            Export model
                          </a>
                          <Link to={`/voice-lab?profile=${p.id}`} className="btn">
                            Voice Lab
                          </Link>
                        </>
                      ) : null}
                      {!projectId && p.status === 'ready' && p.global_speaker_id ? (
                        <button
                          type="button"
                          className="btn"
                          title="Score, audition and curate the exact reference and training evidence"
                          onClick={() => setCurationTarget(p)}
                        >
                          Curate data…
                        </button>
                      ) : null}
                      {!projectId && p.status === 'disabled' ? (
                        <button
                          type="button"
                          className="btn"
                          disabled={enable.isPending && enable.variables === p.id}
                          onClick={() => enable.mutate(p.id)}
                        >
                          {enable.isPending && enable.variables === p.id ? 'Enabling…' : 'Enable'}
                        </button>
                      ) : null}
                      {!projectId && p.status !== 'disabled' ? (
                        <button
                          type="button"
                          className="btn btn-danger"
                          disabled={disable.isPending && disable.variables === p.id}
                          onClick={() => setDisableTarget(p)}
                        >
                          Disable
                        </button>
                      ) : null}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <ConfirmDialog
        open={!!disableTarget}
        title="Disable voice profile?"
        description={disableTarget ? <><span className="font-medium text-zinc-300">{disableTarget.name}</span> will no longer be available for voice replacement or realtime sessions. Existing renders are not removed.</> : undefined}
        confirmLabel="Disable profile"
        tone="danger"
        busy={disable.isPending}
        onCancel={() => setDisableTarget(null)}
        onConfirm={() => {
          if (!disableTarget) return
          disable.mutate(disableTarget.id, { onSuccess: () => setDisableTarget(null) })
        }}
      />
      <TrainingDataDialog
        profile={curationTarget}
        onClose={() => setCurationTarget(null)}
      />
    </div>
  )
}
