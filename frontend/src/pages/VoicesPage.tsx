import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type {
  ConsentType, GlobalSpeakerOut, JobOut, RvcStatusOut, VoiceProfileCreate, VoiceProfileOut,
} from '../lib/api'
import { useProjectScope } from '../lib/projectScope'
import { formatDate } from '../lib/format'
import { AuditionButton } from '../components/AuditionButton'
import { StatusChip } from '../components/StatusChip'
import { Empty, ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { ConfirmDialog, DialogFrame } from '../components/Dialog'
import { showToast } from '../lib/toast'

const CONSENT_LABELS: Record<ConsentType, string> = {
  self: 'Own voice',
  written_consent: 'Written consent',
  owned_content: 'Owned content',
}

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

/** Kick off RVC training for an existing profile from a chosen global speaker's audio. */
function TrainRvcDialog({
  profile,
  onClose,
}: {
  profile: VoiceProfileOut | null
  onClose(): void
}) {
  const queryClient = useQueryClient()
  const [speakerId, setSpeakerId] = useState('')

  // Default to the profile's own source speaker when it has one.
  useEffect(() => {
    setSpeakerId(profile?.global_speaker_id ?? '')
  }, [profile])

  const speakers = useQuery({
    queryKey: ['global-speakers'],
    queryFn: () => api.get<GlobalSpeakerOut[]>('/global-speakers'),
    enabled: !!profile,
  })

  const train = useMutation({
    mutationFn: () =>
      api.post<JobOut>(`/voice-profiles/${profile!.id}/train`, {
        global_speaker_id: speakerId,
        params: {},
      }),
    onSuccess: () => {
      showToast('info', `RVC training queued for ${profile?.name} (~30–60 min)`)
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['voice-profiles'] })
      setSpeakerId('')
      onClose()
    },
  })

  return (
    <DialogFrame
      open={!!profile}
      title="Train RVC model"
      description={
        <>Train a quality RVC model for <span className="font-medium text-zinc-300">{profile?.name}</span> from
        a global speaker's curated audio. GPU job, ~30–60 min at default epochs.</>
      }
      onCancel={train.isPending ? () => undefined : onClose}
    >
      <form
        onSubmit={(event) => {
          event.preventDefault()
          if (speakerId && !train.isPending) train.mutate()
        }}
      >
        <div className="px-5 py-4">
          <label className="label" htmlFor="train-rvc-speaker">Training audio source</label>
          {speakers.isLoading ? (
            <Loading />
          ) : (speakers.data ?? []).length === 0 ? (
            <p className="text-xs text-zinc-500">
              No global speakers yet. Diarize media and run “Match speakers” first — training uses a
              speaker's segments across every file.
            </p>
          ) : (
            <select
              id="train-rvc-speaker"
              className="input"
              value={speakerId}
              onChange={(event) => setSpeakerId(event.target.value)}
            >
              <option value="">Select a global speaker…</option>
              {(speakers.data ?? []).map((speaker) => (
                <option key={speaker.id} value={speaker.id}>
                  {speaker.name} ({speaker.sample_seconds.toFixed(0)}s of speech)
                </option>
              ))}
            </select>
          )}
          {speakers.isError ? <ErrorNote error={speakers.error} /> : null}
          {train.isError ? <div className="mt-2"><ErrorNote error={train.error} /></div> : null}
        </div>
        <div className="flex justify-end gap-2 border-t border-edge px-5 py-4">
          <button type="button" className="btn" disabled={train.isPending} onClick={onClose}>Cancel</button>
          <button type="submit" className="btn btn-accent" disabled={!speakerId || train.isPending}>
            {train.isPending ? 'Queuing…' : 'Queue training'}
          </button>
        </div>
      </form>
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
  const [consentType, setConsentType] = useState<ConsentType>('owned_content')
  const [consentReference, setConsentReference] = useState('')
  const [attestedBy, setAttestedBy] = useState('')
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
      body.append('consent_type', consentType)
      body.append('consent_reference', consentReference.trim())
      body.append('attested_by', attestedBy.trim())
      return api.postForm<VoiceProfileOut>('/rvc/models', body)
    },
    onSuccess: () => {
      setModelFile(null)
      setIndexFile(null)
      setName('')
      setDescription('')
      setConsentReference('')
      if (modelInput.current) modelInput.current.value = ''
      if (indexInput.current) indexInput.current.value = ''
      void queryClient.invalidateQueries({ queryKey: ['voice-profiles'] })
    },
  })
  const canUpload = Boolean(
    status.data?.runtime.installed
      && modelFile
      && name.trim()
      && consentReference.trim()
      && attestedBy.trim(),
  )

  return (
    <section className="mb-7">
      <SectionTitle>Upload RVC model</SectionTitle>
      <div className="card px-4 py-4">
        {status.isLoading ? <Loading /> : status.isError ? <ErrorNote error={status.error} /> : (
          <>
            <div className="mb-3 flex flex-wrap gap-2 text-xs">
              <span className={`rounded border px-2 py-1 ${status.data?.runtime.installed ? 'border-emerald-500/30 bg-emerald-500/5 text-emerald-300' : 'border-amber-500/30 bg-amber-500/5 text-amber-300'}`}>
                V4 managed RVC · {status.data?.runtime.installed ? 'offline + realtime ready' : 'setup required'}
              </span>
            </div>
            {!status.data?.runtime.installed ? (
              <p className="mb-3 text-xs text-amber-300">
                Rebuild the complete Docker image to restore the bundled RVC runtime. Missing: {status.data?.runtime.missing.join(', ')}
              </p>
            ) : null}
            <p className="mb-3 text-xs text-zinc-500">
              Choose an RVC inference weight and, optionally, its FAISS retrieval index.
              Files are validated and copied directly into V4 storage; no server directory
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
                <label><span className="label">Consent type</span><select className="input mt-1 w-full" value={consentType} onChange={(e) => setConsentType(e.target.value as ConsentType)}>
                  <option value="self">Own voice</option><option value="written_consent">Written consent</option><option value="owned_content">Owned content</option>
                </select></label>
                <label><span className="label">Attested by</span><input className="input mt-1 w-full" value={attestedBy} onChange={(e) => setAttestedBy(e.target.value)} placeholder="full name" /></label>
                <label className="md:col-span-2"><span className="label">Consent reference</span><input className="input mt-1 w-full" value={consentReference} onChange={(e) => setConsentReference(e.target.value)} placeholder="contract, release, or ownership record" /></label>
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

export function VoicesPage() {
  const { projectId, project } = useProjectScope()
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [consentType, setConsentType] = useState<ConsentType>('self')
  const [consentReference, setConsentReference] = useState('')
  const [attestedBy, setAttestedBy] = useState('')
  const [disableTarget, setDisableTarget] = useState<VoiceProfileOut | null>(null)
  const [trainTarget, setTrainTarget] = useState<VoiceProfileOut | null>(null)
  const [showCreate, setShowCreate] = useState(false)
  const [showImport, setShowImport] = useState(false)

  const profiles = useQuery({
    queryKey: ['voice-profiles'],
    queryFn: () => api.get<VoiceProfileOut[]>('/voice-profiles'),
  })

  const enable = useMutation({
    mutationFn: (id: string) => api.post<VoiceProfileOut>(`/voice-profiles/${id}/enable`),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['voice-profiles'] }),
  })

  const create = useMutation({
    mutationFn: (body: VoiceProfileCreate) => api.post<VoiceProfileOut>('/voice-profiles', body),
    onSuccess: () => {
      setName('')
      setDescription('')
      setConsentReference('')
      setAttestedBy('')
      void queryClient.invalidateQueries({ queryKey: ['voice-profiles'] })
    },
  })

  const disable = useMutation({
    mutationFn: (id: string) => api.del<void>(`/voice-profiles/${id}`),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['voice-profiles'] }),
  })

  const canSubmit =
    name.trim().length > 0 && consentReference.trim().length > 0 && attestedBy.trim().length > 0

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
          onClick={() => { setShowCreate((v) => !v); setShowImport(false) }}
        >
          {showCreate ? 'Close' : '+ New profile'}
        </button>
        <button
          type="button"
          className="btn"
          onClick={() => { setShowImport((v) => !v); setShowCreate(false) }}
        >
          {showImport ? 'Close' : 'Import RVC model'}
        </button>
        <span className="text-xs text-zinc-600">
          Fastest path: enroll from a curated speaker in the{' '}
          <Link to="/speakers" className="text-violet-300 hover:underline">Speaker registry</Link>.
        </span>
      </div>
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
            consent: {
              type: consentType,
              reference: consentReference.trim(),
              attested_by: attestedBy.trim(),
            },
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

        <fieldset className="mt-4 rounded-md border border-edge px-3 pt-2 pb-3">
          <legend className="px-1 text-[11px] font-medium tracking-wider text-zinc-500 uppercase">
            Consent (required)
          </legend>
          <p className="mb-3 text-xs text-zinc-500">
            A voice profile cannot be created or used for voice replacement without documented
            consent. Record who attested it and a reference to the consent artifact (document id,
            email, contract, …).
          </p>
          <div className="flex flex-wrap gap-3">
            <div className="w-48">
              <label className="label" htmlFor="vp-consent-type">
                Type
              </label>
              <select
                id="vp-consent-type"
                className="input"
                value={consentType}
                onChange={(e) => setConsentType(e.target.value as ConsentType)}
              >
                <option value="self">Own voice</option>
                <option value="written_consent">Written consent</option>
                <option value="owned_content">Owned content</option>
              </select>
            </div>
            <div className="min-w-64 flex-1">
              <label className="label" htmlFor="vp-consent-ref">
                Reference
              </label>
              <input
                id="vp-consent-ref"
                className="input"
                value={consentReference}
                onChange={(e) => setConsentReference(e.target.value)}
                placeholder="e.g. signed release 2026-07-01, doc #123"
              />
            </div>
            <div className="w-56">
              <label className="label" htmlFor="vp-attested">
                Attested by
              </label>
              <input
                id="vp-attested"
                className="input"
                value={attestedBy}
                onChange={(e) => setAttestedBy(e.target.value)}
                placeholder="full name"
              />
            </div>
          </div>
        </fieldset>

        <div className="mt-3 flex items-center gap-3">
          <button type="submit" className="btn btn-accent" disabled={!canSubmit || create.isPending}>
            {create.isPending ? 'Creating…' : 'Create profile'}
          </button>
          {!canSubmit ? (
            <span className="text-[11px] text-zinc-600">
              Name, consent reference and attested-by are required.
            </span>
          ) : null}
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
        <Empty>No voice profiles yet.</Empty>
      ) : (
        <div className="card overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr>
                <th scope="col" className="th">Name</th>
                <th scope="col" className="th">Status</th>
                <th scope="col" className="th">Engine</th>
                <th scope="col" className="th">Consent</th>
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
                  <td className="td">
                    <div className="text-zinc-400">{CONSENT_LABELS[p.consent_type]}</div>
                    <div
                      className="max-w-64 truncate text-xs text-zinc-600"
                      title={`${p.consent_reference} — attested by ${p.consent_attested_by}`}
                    >
                      {p.consent_reference} · {p.consent_attested_by}
                    </div>
                  </td>
                  <td className="td whitespace-nowrap text-zinc-500">{formatDate(p.created_at)}</td>
                  <td className="td text-right">
                    <span className="inline-flex items-center gap-2">
                      {!projectId && p.status === 'enrolling' ? <ReferenceUpload profile={p} /> : null}
                      {p.status === 'ready' && ['rvc-native', 'rvc-applio'].includes(p.engine_id ?? '') ? (
                        <Link to={`/voice-lab?profile=${p.id}`} className="btn">
                          Voice Lab
                        </Link>
                      ) : null}
                      {!projectId && p.status === 'ready' && !['rvc-native', 'rvc-applio'].includes(p.engine_id ?? '') ? (
                        <button
                          type="button"
                          className="btn"
                          title="Train an RVC quality model for this profile from a global speaker's audio"
                          onClick={() => setTrainTarget(p)}
                        >
                          Train RVC…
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
      <TrainRvcDialog profile={trainTarget} onClose={() => setTrainTarget(null)} />
    </div>
  )
}
