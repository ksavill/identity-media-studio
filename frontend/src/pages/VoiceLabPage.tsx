import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import {
  DEFAULT_SPEECH_CONTROLS,
  api,
  voiceLabAudioUrl,
  voiceLabVoicePreviewUrl,
} from '../lib/api'
import type {
  JobOut,
  ProjectOut,
  PronunciationDictionaryOut,
  SpeechControls,
  VoiceLabMode,
  VoiceLabRenderOut,
  VoiceLabStatusOut,
  VoiceLabVoicePreviewOut,
  VoiceProfileOut,
} from '../lib/api'
import { ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { AdvancedSection, AdvancedSummaryChip } from '../components/AdvancedSection'
import { HelpTip } from '../components/HelpTip'
import { StatusChip } from '../components/StatusChip'
import { formatDate } from '../lib/format'
import { showToast } from '../lib/toast'
import { VoiceModelEvaluationPanel } from '../components/VoiceModelEvaluationPanel'
import { SpeechControlsPanel } from '../components/SpeechControlsPanel'
import { ConfirmDialog } from '../components/Dialog'

const FALLBACK_VOICES = [
  'alloy', 'ash', 'ballad', 'coral', 'echo', 'fable', 'nova',
  'onyx', 'sage', 'shimmer', 'verse', 'marin', 'cedar',
]

export function VoiceLabPage() {
  const queryClient = useQueryClient()
  const fileRef = useRef<HTMLInputElement>(null)
  const [searchParams] = useSearchParams()
  const [mode, setMode] = useState<VoiceLabMode>('upload')
  // Deep links from the registry/library preselect the voice (?profile=).
  const [profileId, setProfileId] = useState(() => searchParams.get('profile') ?? '')
  const [projectId, setProjectId] = useState(() => searchParams.get('project') ?? '')
  const [file, setFile] = useState<File | null>(null)
  const [isolateVocals, setIsolateVocals] = useState(false)
  const [pitchShiftSemitones, setPitchShiftSemitones] = useState(0)
  const [script, setScript] = useState('')
  const [language, setLanguage] = useState('en')
  const [voice, setVoice] = useState('marin')
  const [instructions, setInstructions] = useState(
    'Speak naturally with clear phrasing and a warm, conversational delivery.',
  )
  const [speechControls, setSpeechControls] = useState<SpeechControls>(
    DEFAULT_SPEECH_CONTROLS,
  )
  const [deleteTarget, setDeleteTarget] = useState<VoiceLabRenderOut | null>(null)

  const profiles = useQuery({
    queryKey: ['voice-profiles'],
    queryFn: () => api.get<VoiceProfileOut[]>('/voice-profiles'),
  })
  const projects = useQuery({
    queryKey: ['projects'],
    queryFn: () => api.get<ProjectOut[]>('/projects'),
  })
  const pronunciationDictionary = useQuery({
    queryKey: ['pronunciation-dictionary', projectId],
    queryFn: () => api.get<PronunciationDictionaryOut>(
      `/projects/${projectId}/pronunciations`,
    ),
    enabled: mode === 'script' && Boolean(projectId),
  })
  const status = useQuery({
    queryKey: ['voice-lab-status'],
    queryFn: () => api.get<VoiceLabStatusOut>('/voice-lab/status'),
  })
  const renders = useQuery({
    queryKey: ['voice-lab-renders'],
    queryFn: () => api.get<VoiceLabRenderOut[]>('/voice-lab/renders'),
    refetchInterval: (query) => {
      const current = query.state.data
      return current?.some((render) => ['pending', 'running'].includes(render.status))
        ? 2_000
        : 15_000
    },
  })

  const rvcProfiles = useMemo(
    () =>
      (profiles.data ?? []).filter(
        (p) => p.status === 'ready' && ['rvc-native', 'rvc-applio'].includes(p.engine_id ?? ''),
      ),
    [profiles.data],
  )
  const selectedProfile = profileId || rvcProfiles[0]?.id || ''
  const profileNames = new Map((profiles.data ?? []).map((p) => [p.id, p.name]))

  const [justQueued, setJustQueued] = useState(false)
  const created = () => {
    showToast('info', 'Voice Lab render queued')
    setFile(null)
    if (fileRef.current) fileRef.current.value = ''
    setJustQueued(true)
    window.setTimeout(() => setJustQueued(false), 5000)
    void queryClient.invalidateQueries({ queryKey: ['voice-lab-renders'] })
    void queryClient.invalidateQueries({ queryKey: ['jobs'] })
  }

  const uploadRender = useMutation({
    mutationFn: () => {
      if (!file) throw new Error('Choose an audio or video file')
      const body = new FormData()
      body.append('file', file)
      body.append('voice_profile_id', selectedProfile)
      body.append('isolate_vocals', String(isolateVocals))
      body.append('pitch_shift_semitones', String(pitchShiftSemitones))
      if (projectId) body.append('project_id', projectId)
      return api.postForm<VoiceLabRenderOut>('/voice-lab/renders/upload', body)
    },
    onSuccess: created,
  })

  const scriptRender = useMutation({
    mutationFn: () => api.post<VoiceLabRenderOut>('/voice-lab/renders/script', {
      text: script.trim(),
      voice_profile_id: selectedProfile,
      project_id: projectId || null,
      language,
      voice,
      instructions: instructions.trim(),
      speech_controls: speechControls,
      pitch_shift_semitones: pitchShiftSemitones,
    }),
    onSuccess: created,
  })
  const deleteRender = useMutation({
    mutationFn: (renderId: string) => api.del<void>(`/voice-lab/renders/${renderId}`),
    onSuccess: () => {
      showToast('ok', 'Voice Lab audition deleted')
      setDeleteTarget(null)
      void queryClient.invalidateQueries({ queryKey: ['voice-lab-renders'] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
    onError: (error) => {
      showToast('err', error instanceof Error ? error.message : 'Could not delete audition')
    },
  })

  const currentError = mode === 'upload' ? uploadRender.error : scriptRender.error
  const busy = uploadRender.isPending || scriptRender.isPending
  const scopedProjectName = projectId
    ? (projects.data ?? []).find((project) => project.id === projectId)?.name
    : undefined
  const deliveryChips: ReactNode[] = []
  if (pitchShiftSemitones !== 0) {
    deliveryChips.push(
      <AdvancedSummaryChip key="pitch">pitch {formatPitch(pitchShiftSemitones)}</AdvancedSummaryChip>,
    )
  }
  if (mode === 'upload' && isolateVocals) {
    deliveryChips.push(<AdvancedSummaryChip key="isolate">isolate vocals</AdvancedSummaryChip>)
  }
  if (scopedProjectName) {
    deliveryChips.push(<AdvancedSummaryChip key="project">{scopedProjectName}</AdvancedSummaryChip>)
  }
  const canSubmit = Boolean(
    selectedProfile
      && (mode === 'upload' ? file : script.trim() && status.data?.openai_configured),
  )

  if (profiles.isLoading || status.isLoading) return <Loading />
  if (profiles.isError) return <ErrorNote error={profiles.error} />
  if (status.isError) return <ErrorNote error={status.error} />

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        title="Voice Lab"
        sub="Convert a clean single-speaker file, or generate a performance from text and render it through a target RVC voice."
      />

      <div className="mb-5 grid gap-3 sm:grid-cols-3">
        <Readiness label="RVC runtime" ready={Boolean(status.data?.rvc_runtime_installed)} detail="whole-file conversion" />
        <Readiness
          label="Target voices"
          ready={rvcProfiles.length > 0}
          detail={
            rvcProfiles.length > 0
              ? `${rvcProfiles.length} ready RVC profile${rvcProfiles.length === 1 ? '' : 's'}`
              : <>none ready — <Link to="/voices" className="text-violet-300 hover:underline">import a model</Link> or <Link to="/speakers" className="text-violet-300 hover:underline">train from a speaker</Link></>
          }
        />
        <Readiness label="OpenAI speech" ready={Boolean(status.data?.openai_configured)} detail={status.data?.tts_model ?? 'script mode'} />
      </div>

      <section className="mb-8">
        <SectionTitle>Create</SectionTitle>
        <div className="card overflow-hidden">
          <div className="flex border-b border-edge" role="tablist" aria-label="Voice Lab input mode">
            <ModeButton active={mode === 'upload'} onClick={() => setMode('upload')}>
              Upload speech
            </ModeButton>
            <ModeButton active={mode === 'script'} onClick={() => setMode('script')}>
              Generate from text
            </ModeButton>
          </div>

          <form
            className="space-y-5 px-5 py-5"
            onSubmit={(event) => {
              event.preventDefault()
              if (!canSubmit || busy) return
              if (mode === 'upload') uploadRender.mutate()
              else scriptRender.mutate()
            }}
          >
            <label className="block">
              <span className="label flex items-center gap-1.5">
                Voice
                <HelpTip>
                  A voice is a trained model (RVC) built from a person's speech.
                  Create one from the Speaker registry or import a model in the
                  Voice library.
                </HelpTip>
              </span>
              <select
                className="input mt-1 w-full"
                value={selectedProfile}
                onChange={(event) => setProfileId(event.target.value)}
              >
                {rvcProfiles.length === 0 ? <option value="">No ready RVC profiles</option> : null}
                {rvcProfiles.map((profile) => (
                  <option key={profile.id} value={profile.id}>{profile.name}</option>
                ))}
              </select>
            </label>

            {mode === 'upload' ? (
              <div className="space-y-4">
                <label className="block">
                  <span className="label">Source speech</span>
                  <input
                    ref={fileRef}
                    type="file"
                    accept="audio/*,video/*,.wav,.mp3,.flac,.m4a,.ogg,.mp4,.mkv"
                    className="input mt-1 w-full"
                    onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                  />
                  <span className="mt-1 block text-[11px] text-zinc-600">
                    Best with one speaker and minimal echo. No diarization is required.
                  </span>
                </label>
              </div>
            ) : (
              <div className="space-y-4">
                <p className="text-xs text-zinc-500">
                  Your script is first performed by a narrator voice, then converted into the target voice.
                </p>
                {!status.data?.openai_configured ? (
                  <div className="rounded-md border border-amber-400/25 bg-amber-400/10 px-3 py-2 text-xs text-amber-300">
                    OpenAI is not configured. Add an API key in <Link to="/settings" className="underline">System settings</Link> or ask an administrator.
                  </div>
                ) : null}
                <label className="block">
                  <span className="label">Script</span>
                  <textarea
                    className="input mt-1 min-h-40 w-full resize-y"
                    maxLength={4096}
                    value={script}
                    onChange={(event) => setScript(event.target.value)}
                    placeholder="Enter what the generated voice should say…"
                  />
                  <span className="mt-1 block text-right text-[11px] text-zinc-600">{script.length}/4096</span>
                </label>
                <div className="grid gap-3 sm:grid-cols-[10rem_1fr]">
                  <label>
                    <span className="label">Script language</span>
                    <input
                      className="input mt-1"
                      maxLength={35}
                      value={language}
                      onChange={(event) => setLanguage(event.target.value)}
                      placeholder="en-US"
                    />
                  </label>
                  <div className="rounded-md border border-edge bg-ink/40 px-3 py-2.5 text-xs text-zinc-500">
                    {!projectId ? (
                      <>Select a project to apply its pronunciation dictionary.</>
                    ) : pronunciationDictionary.isLoading ? (
                      <>Loading pronunciation dictionary…</>
                    ) : pronunciationDictionary.isError ? (
                      <span className="text-red-300">Dictionary could not be loaded.</span>
                    ) : (
                      <>
                        Dictionary revision {pronunciationDictionary.data?.revision ?? 0}
                        {' · '}
                        {(pronunciationDictionary.data?.entries ?? []).filter((entry) => entry.active).length}
                        {' active '}
                        entr{(pronunciationDictionary.data?.entries ?? []).filter((entry) => entry.active).length === 1 ? 'y' : 'ies'}
                        {' · '}
                        <Link
                          className="text-violet-300 hover:underline"
                          to={`/projects/${projectId}/settings`}
                        >
                          manage
                        </Link>
                      </>
                    )}
                  </div>
                </div>
                <AdvancedSection
                  id="voicelab.narrator"
                  label="Narrator voice"
                  summary={<AdvancedSummaryChip>{voice}</AdvancedSummaryChip>}
                >
                  <PerformanceVoicePicker
                    voices={status.data?.tts_voices ?? FALLBACK_VOICES}
                    value={voice}
                    configured={Boolean(status.data?.openai_configured)}
                    onChange={setVoice}
                  />
                </AdvancedSection>
                <div className="rounded-md border border-amber-400/20 bg-amber-400/5 px-3 py-2.5 text-[11px] leading-relaxed text-amber-100/75">
                  <span className="font-semibold text-amber-200">Pitch-matching guidance:</span>{' '}
                  select the performance voice whose natural speaking register sounds most similar to the target RVC voice. A closer starting pitch usually needs less semitone correction and reduces strained or unnatural conversion. All preview and generated speech is AI-generated.
                </div>
              </div>
            )}

            <AdvancedSection
              id="voicelab.delivery"
              label="Delivery & pitch options"
              summary={deliveryChips.length > 0 ? deliveryChips : undefined}
            >
              <div className="space-y-4">
                <PitchControl value={pitchShiftSemitones} onChange={setPitchShiftSemitones} />
                {mode === 'script' ? (
                  <>
                    <SpeechControlsPanel
                      capabilities={status.data?.tts_control_capabilities}
                      value={speechControls}
                      onChange={setSpeechControls}
                      pronunciationDetail={
                        projectId
                          ? `Project dictionary revision ${pronunciationDictionary.data?.revision ?? 0} will be frozen into this render.`
                          : 'Select a project to freeze its pronunciation dictionary into this render.'
                      }
                    />
                    <label className="block">
                      <span className="label">
                        Additional delivery instructions · instruction-guided
                      </span>
                      <input
                        className="input mt-1 w-full"
                        maxLength={1000}
                        value={instructions}
                        onChange={(event) => setInstructions(event.target.value)}
                      />
                    </label>
                  </>
                ) : null}
                <label className="block">
                  <span className="label">Project scope</span>
                  <select
                    className="input mt-1 w-full"
                    value={projectId}
                    onChange={(event) => setProjectId(event.target.value)}
                  >
                    <option value="">Workspace audition · no project dictionary</option>
                    {(projects.data ?? []).map((project) => (
                      <option key={project.id} value={project.id}>{project.name}</option>
                    ))}
                  </select>
                  <span className="mt-1 block text-[11px] text-zinc-600">
                    Project scope applies its frozen pronunciation revision and charges the
                    project processing quota.
                  </span>
                </label>
                {mode === 'upload' ? (
                  <label className="flex items-start gap-2 rounded-md border border-edge bg-ink/40 px-3 py-2.5 text-sm text-zinc-400">
                    <input
                      type="checkbox"
                      className="mt-0.5"
                      checked={isolateVocals}
                      onChange={(event) => setIsolateVocals(event.target.checked)}
                    />
                    <span>
                      <span className="block text-zinc-300">Isolate vocals before conversion</span>
                      <span className="block text-[11px] text-zinc-600">Use for music or mixed background audio; it adds a separation pass.</span>
                    </span>
                  </label>
                ) : null}
              </div>
            </AdvancedSection>

            <div className="flex flex-wrap items-center gap-3 border-t border-edge pt-4">
              <button type="submit" className="btn btn-accent" disabled={!canSubmit || busy}>
                {busy ? 'Queuing…' : mode === 'upload' ? 'Convert voice' : 'Generate voice'}
              </button>
              {justQueued ? (
                <span className="text-xs font-medium text-emerald-300">Queued ✓ — track it under Recent auditions below</span>
              ) : (
                <span className="text-[11px] text-zinc-600">
                  Run controls are ephemeral workspace choices; the output keeps non-secret provenance.
                </span>
              )}
            </div>
            {currentError ? <ErrorNote error={currentError} /> : null}
          </form>
        </div>
      </section>

      <section className="mb-10">
        <SectionTitle>Recent auditions</SectionTitle>
        {renders.isLoading ? <Loading /> : renders.isError ? <ErrorNote error={renders.error} /> : (
          <div className="space-y-3">
            {(renders.data ?? []).length === 0 ? (
              <div className="card px-4 py-7 text-center text-sm text-zinc-500">No Voice Lab renders yet.</div>
            ) : (renders.data ?? []).map((render) => (
              <ResultCard
                key={render.id}
                render={render}
                profileName={profileNames.get(render.voice_profile_id) ?? 'Unknown profile'}
                deleting={deleteRender.isPending && deleteRender.variables === render.id}
                onDelete={() => setDeleteTarget(render)}
              />
            ))}
          </div>
        )}
      </section>

      <div className="mb-10">
        <AdvancedSection id="voicelab.evaluations" label="Blind model comparisons (advanced)">
          <VoiceModelEvaluationPanel />
        </AdvancedSection>
      </div>
      <ConfirmDialog
        open={deleteTarget !== null}
        title="Delete this audition?"
        description={deleteTarget ? (
          <>
            <span className="font-medium text-zinc-300">{deleteTarget.display_name}</span>
            {' '}will be removed from Recent auditions and its audio links will stop working.
            Required audit and provenance artifacts are retained according to workspace policy.
            This action cannot be undone.
          </>
        ) : undefined}
        confirmLabel="Delete audition"
        tone="danger"
        busy={deleteRender.isPending}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => {
          if (deleteTarget) deleteRender.mutate(deleteTarget.id)
        }}
      />
    </div>
  )
}

function ModeButton({ active, onClick, children }: { active: boolean; onClick(): void; children: string }) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={active}
      className={`flex-1 px-4 py-3 text-sm font-medium ${active ? 'bg-violet-400/10 text-violet-300' : 'text-zinc-500 hover:bg-panel2 hover:text-zinc-200'}`}
      onClick={onClick}
    >
      {children}
    </button>
  )
}

function Readiness({ label, ready, detail }: { label: string; ready: boolean; detail: ReactNode }) {
  return (
    <div className="card px-3 py-2.5">
      <div className="flex items-center gap-2 text-xs font-medium text-zinc-300">
        <span className={`h-2 w-2 rounded-full ${ready ? 'bg-emerald-400' : 'bg-amber-400'}`} />
        {label}
      </div>
      <div className="mt-1 text-[11px] text-zinc-600">{detail}</div>
    </div>
  )
}

function PerformanceVoicePicker({
  voices,
  value,
  configured,
  onChange,
}: {
  voices: string[]
  value: string
  configured: boolean
  onChange(value: string): void
}) {
  const audioRef = useRef<HTMLAudioElement>(null)
  const [activeVoice, setActiveVoice] = useState<string | null>(null)
  const [previews, setPreviews] = useState<Record<string, VoiceLabVoicePreviewOut>>({})
  const preview = useMutation({
    mutationFn: (name: string) =>
      api.post<VoiceLabVoicePreviewOut>(`/voice-lab/voices/${encodeURIComponent(name)}/preview`, {}),
    onSuccess: (result) => {
      setPreviews((current) => ({ ...current, [result.voice]: result }))
      setActiveVoice(result.voice)
    },
  })
  const activePreview = activeVoice ? previews[activeVoice] : undefined
  const previewUrl = activePreview
    ? voiceLabVoicePreviewUrl(activePreview.voice, activePreview.revision)
    : null

  useEffect(() => {
    if (!previewUrl || !audioRef.current) return
    audioRef.current.load()
    void audioRef.current.play().catch(() => undefined)
  }, [previewUrl])

  const audition = (name: string) => {
    onChange(name)
    if (previews[name]) {
      setActiveVoice(name)
      if (activeVoice === name) void audioRef.current?.play().catch(() => undefined)
      return
    }
    preview.mutate(name)
  }

  return (
    <div className="rounded-md border border-edge bg-ink/40 px-3 py-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="label">OpenAI performance voice</div>
          <p className="mt-1 text-[11px] text-zinc-600">Preview identical neutral speech, then select the closest carrier voice.</p>
        </div>
        <a
          href="https://openai.fm"
          target="_blank"
          rel="noreferrer"
          className="text-[11px] text-violet-300 hover:underline"
        >
          Explore on OpenAI.fm ↗
        </a>
      </div>

      <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {voices.map((name) => {
          const selected = value === name
          const loading = preview.isPending && preview.variables === name
          return (
            <div
              key={name}
              className={`rounded-md border px-2.5 py-2 ${selected ? 'border-violet-400/40 bg-violet-400/10' : 'border-edge bg-panel2/40'}`}
            >
              <div className="flex items-center justify-between gap-2">
                <button
                  type="button"
                  className={`min-w-0 flex-1 truncate text-left text-xs font-medium capitalize ${selected ? 'text-violet-200' : 'text-zinc-300'}`}
                  aria-pressed={selected}
                  onClick={() => onChange(name)}
                >
                  {name}
                  {name === 'marin' || name === 'cedar' ? (
                    <span className="ml-1.5 text-[9px] font-normal tracking-wide text-emerald-300 uppercase">recommended</span>
                  ) : null}
                </button>
                <button
                  type="button"
                  className="btn px-2 py-1 text-[10px]"
                  disabled={!configured || preview.isPending}
                  title={!configured ? 'Configure OpenAI in Settings to generate previews' : `Preview ${name}`}
                  onClick={() => audition(name)}
                >
                  {loading ? 'Loading…' : activeVoice === name ? 'Play' : 'Preview'}
                </button>
              </div>
            </div>
          )
        })}
      </div>

      {previewUrl && activePreview ? (
        <div className="mt-3 rounded-md border border-violet-400/20 bg-violet-400/5 px-3 py-2.5">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[11px]">
            <span className="font-medium capitalize text-violet-200">Previewing {activePreview.voice}</span>
            <span className="text-zinc-600">AI-generated · {activePreview.model}</span>
          </div>
          <audio ref={audioRef} controls preload="none" className="w-full" src={previewUrl} />
        </div>
      ) : (
        <p className="mt-3 text-[11px] text-zinc-600">
          First play makes one short OpenAI Speech API request for that voice; the sample is then cached and reused.
        </p>
      )}
      {preview.isError ? <div className="mt-3"><ErrorNote error={preview.error} /></div> : null}
    </div>
  )
}

function PitchControl({ value, onChange }: { value: number; onChange(value: number): void }) {
  return (
    <div className="rounded-md border border-edge bg-ink/40 px-3 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="label">RVC pitch adjustment</div>
          <p className="mt-1 text-[11px] text-zinc-600">Semitones applied during voice conversion</p>
        </div>
        <span className="rounded border border-violet-400/25 bg-violet-400/10 px-2 py-1 text-xs font-semibold tabular-nums text-violet-200">
          {formatPitch(value)}
        </span>
      </div>
      <div className="mt-3 flex items-center gap-3">
        <span className="text-[10px] tabular-nums text-zinc-600">−24</span>
        <input
          type="range"
          min={-24}
          max={24}
          step={1}
          value={value}
          aria-label="RVC pitch adjustment in semitones"
          className="h-2 flex-1 cursor-pointer accent-violet-400"
          onChange={(event) => onChange(event.currentTarget.valueAsNumber)}
        />
        <span className="text-[10px] tabular-nums text-zinc-600">+24</span>
        <button type="button" className="btn px-2 py-1 text-xs" onClick={() => onChange(0)} disabled={value === 0}>
          Reset
        </button>
      </div>
      <p className="mt-2 text-[11px] leading-relaxed text-zinc-500">
        Start at 0. If the carrier register is much lower than the target, audition +12; if it is much higher, audition −12. Smaller shifts usually sound more natural. RMVPE pitch tracking remains enabled.
      </p>
    </div>
  )
}

function formatPitch(value: number): string {
  return `${value > 0 ? '+' : ''}${value} st`
}

function ResultCard({
  render,
  profileName,
  deleting,
  onDelete,
}: {
  render: VoiceLabRenderOut
  profileName: string
  deleting: boolean
  onDelete(): void
}) {
  const tts = render.params.tts as { voice?: string } | undefined
  const pitch = Number(render.params.pitch_shift_semitones ?? 0)
  const displayStatus = ['failed', 'canceled'].includes(render.job?.status ?? '')
    ? render.job!.status
    : render.status
  const active = ['pending', 'queued', 'running'].includes(displayStatus)
  return (
    <div className="card px-4 py-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="truncate text-sm font-medium text-zinc-200" title={render.display_name}>{render.display_name}</div>
          <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-zinc-600">
            <span>{render.mode === 'script' ? `text via OpenAI ${tts?.voice ?? ''}` : 'uploaded file'}</span>
            <span>→ {profileName}</span>
            <span>pitch {formatPitch(pitch)}</span>
            <span>{formatDate(render.created_at)}</span>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <StatusChip status={displayStatus} title={render.error ?? render.job?.error ?? undefined} />
          <button
            type="button"
            className="btn btn-danger px-2.5 py-1 text-xs"
            disabled={active || deleting}
            aria-label={`Delete audition ${render.display_name}`}
            title={active ? 'Wait for the audition to finish before deleting it' : 'Delete audition'}
            onClick={onDelete}
          >
            {deleting ? 'Deleting…' : 'Delete'}
          </button>
        </div>
      </div>

      {render.status === 'succeeded' ? (
        <div className="mt-4 grid gap-3 lg:grid-cols-2">
          <div className="lg:col-span-2 text-[11px] text-zinc-500">
            A/B audition — compare the same performance before and after RVC conversion.
          </div>
          <AudioPreview label={render.mode === 'script' ? 'A · OpenAI carrier' : 'A · Original'} src={voiceLabAudioUrl(render.id, 'source')} />
          <AudioPreview label={`B · RVC output · ${profileName} · ${formatPitch(pitch)}`} src={voiceLabAudioUrl(render.id, 'output')} />
          <div className="lg:col-span-2">
            <div className="mb-2 text-[11px] text-amber-200">
              The RVC output is synthetic audio with a signed disclosure and Studio-native
              in-band watermark. Script-mode carrier speech is marked separately.
            </div>
            <a className="btn btn-accent" href={voiceLabAudioUrl(render.id, 'output', true)} download>
              Download output
            </a>
          </div>
        </div>
      ) : (
        <div className="mt-4 space-y-3">
          <JobObservability render={render} job={render.job} />
          {render.status === 'failed' ? <ErrorNote error={render.error} /> : null}
        </div>
      )}
    </div>
  )
}

interface PipelineStage {
  at: number
  label: string
}

function pipelineStages(render: VoiceLabRenderOut): PipelineStage[] {
  const stages: PipelineStage[] = []
  if (render.mode === 'script') stages.push({ at: 0.05, label: 'OpenAI speech' })
  stages.push({ at: 0.18, label: 'Normalize audio' })
  if (render.params.isolate_vocals) stages.push({ at: 0.28, label: 'Isolate vocals' })
  stages.push(
    { at: 0.48, label: 'RVC conversion' },
    { at: 0.96, label: 'Save result' },
  )
  return stages
}

function elapsedLabel(startedAt: string | null): string {
  if (!startedAt) return 'not started'
  const elapsedSeconds = Math.max(0, Math.floor((Date.now() - Date.parse(startedAt)) / 1000))
  const minutes = Math.floor(elapsedSeconds / 60)
  const seconds = elapsedSeconds % 60
  return minutes > 0 ? `${minutes}m ${seconds}s elapsed` : `${seconds}s elapsed`
}

function heartbeatLabel(heartbeatAt: string | null): { label: string; active: boolean } {
  if (!heartbeatAt) return { label: 'worker starting', active: false }
  const ageSeconds = Math.max(0, Math.floor((Date.now() - Date.parse(heartbeatAt)) / 1000))
  return {
    label: ageSeconds < 2 ? 'worker active now' : `worker active ${ageSeconds}s ago`,
    active: ageSeconds <= 30,
  }
}

function JobObservability({ render, job }: { render: VoiceLabRenderOut; job: JobOut | null }) {
  if (!job) {
    return (
      <div className="rounded-md border border-edge bg-ink/40 px-3 py-3 text-xs text-zinc-500">
        Waiting for live job details…
      </div>
    )
  }

  const stages = pipelineStages(render)
  const progress = Math.max(0, Math.min(1, job.progress))
  const percent = Math.round(progress * 100)
  let currentIndex = 0
  stages.forEach((stage, index) => {
    if (progress >= stage.at) currentIndex = index
  })
  const heartbeat = heartbeatLabel(job.heartbeat_at)
  const running = job.status === 'running'
  const message = job.progress_message
    || (job.status === 'queued' ? 'Waiting for the GPU worker' : `Job ${job.status}`)

  return (
    <div className="rounded-md border border-edge bg-ink/40 px-3 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className={`size-2 shrink-0 rounded-full ${running && heartbeat.active ? 'animate-pulse bg-emerald-400' : job.status === 'queued' ? 'bg-amber-400' : 'bg-zinc-600'}`} />
          <span className="truncate text-xs font-medium text-zinc-300">{message}</span>
        </div>
        <span className="text-xs font-semibold tabular-nums text-violet-300">{percent}%</span>
      </div>

      <div
        className="mt-2 h-1.5 overflow-hidden rounded-full bg-edge2"
        role="progressbar"
        aria-label={message}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
      >
        <div className="h-full rounded-full bg-violet-400 transition-[width] duration-500" style={{ width: `${percent}%` }} />
      </div>

      <div className="mt-2 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-[11px] text-zinc-600">
        <span>{elapsedLabel(job.started_at)}</span>
        {running ? (
          <span className={heartbeat.active ? 'text-emerald-400/80' : 'text-amber-300'}>{heartbeat.label}</span>
        ) : (
          <span>{job.status}</span>
        )}
      </div>

      <div className="mt-3 flex flex-wrap gap-1.5" aria-label="Voice Lab pipeline stages">
        {stages.map((stage, index) => {
          const done = job.status === 'succeeded' || index < currentIndex
          const active = running && index === currentIndex
          const failed = ['failed', 'canceled'].includes(job.status) && index === currentIndex
          return (
            <span
              key={stage.label}
              className={`inline-flex items-center gap-1 rounded-full border px-2 py-1 text-[10px] ${
                done
                  ? 'border-emerald-400/20 bg-emerald-400/10 text-emerald-300'
                  : active
                    ? 'border-violet-400/30 bg-violet-400/10 text-violet-200'
                    : failed
                      ? 'border-red-400/25 bg-red-400/10 text-red-300'
                      : 'border-edge bg-panel2/40 text-zinc-600'
              }`}
            >
              <span>{done ? '✓' : active ? '●' : failed ? '×' : '○'}</span>
              {stage.label}
            </span>
          )
        })}
      </div>
    </div>
  )
}

function AudioPreview({ label, src }: { label: string; src: string }) {
  return (
    <div className="rounded-md border border-edge bg-ink/40 px-3 py-2.5">
      <div className="mb-2 text-[11px] font-medium text-zinc-500">{label}</div>
      <audio controls preload="none" className="w-full" src={src} />
    </div>
  )
}
