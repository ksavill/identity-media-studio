import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { EngineOut, EngineTask, OpenAiProviderStatusOut, SettingsMap } from '../lib/api'
import { AdvancedSection } from '../components/AdvancedSection'
import { ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { ConfirmDialog } from '../components/Dialog'

const PROVIDER_KEYS: { key: string; label: string; help: string }[] = [
  {
    key: 'hf_token',
    label: 'Hugging Face token',
    help: 'Required to download gated pyannote diarization/embedding models.',
  },
  {
    key: 'openai_api_key',
    label: 'OpenAI API key',
    help: 'Used by API transcription and Voice Lab text-to-speech generation.',
  },
]

const TASK_ORDER: EngineTask[] = [
  'separation',
  'diarization',
  'asr',
  'alignment',
  'restoration',
  'audio_events',
  'transcript_safety',
  'translation',
  'diarize_transcribe',
  'embedding',
  'semantic_embedding',
  'vc',
  'tts',
]

const TASK_LABELS: Record<EngineTask, string> = {
  separation: 'Source separation',
  diarization: 'Diarization',
  asr: 'Transcription (ASR)',
  alignment: 'Word forced alignment',
  restoration: 'Audio restoration',
  audio_events: 'Audio event detection',
  transcript_safety: 'Transcript safety screening',
  translation: 'Transcript translation',
  diarize_transcribe: 'Diarize + transcribe',
  embedding: 'Speaker embedding',
  semantic_embedding: 'Semantic search embedding',
  detection: 'Face and object detection',
  tracking: 'Video face tracking',
  captioning: 'Image and scene captioning',
  generation: 'Media generation',
  replacement: 'Generative replacement',
  vc: 'Voice conversion',
  tts: 'Speech generation (TTS)',
}

function linkify(text: string): ReactNode[] {
  return text.split(/(https?:\/\/[^\s]+)/g).map((part, i) =>
    /^https?:\/\//.test(part) ? (
      <a
        key={i}
        href={part}
        target="_blank"
        rel="noreferrer"
        className="break-all text-violet-300 underline decoration-violet-400/40 hover:text-violet-200"
      >
        {part}
      </a>
    ) : (
      <span key={i}>{part}</span>
    ),
  )
}

function ProviderField({
  settingKey,
  label,
  help,
  settings,
}: {
  settingKey: string
  label: string
  help: string
  settings: SettingsMap
}) {
  const queryClient = useQueryClient()
  const [draft, setDraft] = useState('')
  const [confirmClear, setConfirmClear] = useState(false)
  const entry = settings[settingKey]

  const save = useMutation({
    mutationFn: (value: string | null) =>
      api.put<SettingsMap>('/settings', { key: settingKey, value }),
    onSuccess: (data) => {
      setDraft('')
      queryClient.setQueryData(['settings'], data)
      void queryClient.invalidateQueries({ queryKey: ['openai-provider-status'] })
      void queryClient.invalidateQueries({ queryKey: ['engines'] })
      void queryClient.invalidateQueries({ queryKey: ['voice-lab-status'] })
    },
  })

  return (
    <div className="card px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-sm font-medium text-zinc-200">{label}</div>
          <div className="text-xs text-zinc-500">{help}</div>
        </div>
        <div className="text-right">
          {entry?.configured ? (
            <>
              <span className="mono text-zinc-300">{entry.value ?? '••••••••'}</span>
              <span className="ml-2 rounded-sm border border-edge bg-ink px-1.5 py-0.5 text-[10px] text-zinc-500 uppercase">
                {entry.source ?? 'set'}
              </span>
            </>
          ) : (
            <span className="text-xs text-zinc-600">not configured</span>
          )}
        </div>
      </div>
      <form
        className="mt-3 flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (draft.trim()) save.mutate(draft.trim())
        }}
      >
        <input
          type="password"
          className="input max-w-96 flex-1"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder={entry?.configured ? 'Enter new value to replace…' : 'Enter value…'}
          autoComplete="off"
        />
        <button type="submit" className="btn btn-accent" disabled={!draft.trim() || save.isPending}>
          {save.isPending ? 'Saving…' : 'Save'}
        </button>
        <button
          type="button"
          className="btn btn-danger"
          disabled={!entry?.configured || save.isPending || entry?.source === 'env'}
          title={
            entry?.source === 'env'
              ? 'Value comes from the environment and cannot be cleared here'
              : 'Remove the stored value'
          }
          onClick={() => setConfirmClear(true)}
        >
          Clear
        </button>
      </form>
      {save.isError ? (
        <div className="mt-2">
          <ErrorNote error={save.error} />
        </div>
      ) : null}
      <ConfirmDialog
        open={confirmClear}
        title={`Clear ${label}?`}
        description="The stored credential will be removed. Features that depend on it may stop working until a new value is saved."
        confirmLabel="Clear value"
        tone="danger"
        busy={save.isPending}
        onCancel={() => setConfirmClear(false)}
        onConfirm={() => save.mutate(null, { onSuccess: () => setConfirmClear(false) })}
      />
    </div>
  )
}

function OpenAiStatusCard() {
  const queryClient = useQueryClient()
  const status = useQuery({
    queryKey: ['openai-provider-status'],
    queryFn: () => api.get<OpenAiProviderStatusOut>('/settings/openai/status'),
  })
  const test = useMutation({
    mutationFn: () => api.post<OpenAiProviderStatusOut>('/settings/openai/test'),
    onSuccess: (data) => queryClient.setQueryData(['openai-provider-status'], data),
  })
  const current = test.data ?? status.data

  return (
    <div className="card px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 text-sm font-medium text-zinc-200">
            <span className={`h-2 w-2 rounded-full ${current?.reachable === true ? 'bg-emerald-400' : current?.configured ? 'bg-amber-400' : 'bg-zinc-600'}`} />
            OpenAI provider status
          </div>
          <div className="mt-1 text-xs text-zinc-500">
            {current?.reachable === true
              ? current.detail
              : current?.reachable === false
                ? current.detail
                : current?.configured
                  ? `Key configured from ${current.source}; connection not tested`
                  : 'No API key configured'}
          </div>
          <div className="mt-1 text-[11px] text-zinc-600">Voice Lab model: {current?.model ?? 'gpt-4o-mini-tts'}</div>
        </div>
        <button className="btn" type="button" disabled={!current?.configured || test.isPending} onClick={() => test.mutate()}>
          {test.isPending ? 'Testing…' : 'Test connection'}
        </button>
      </div>
      <p className="mt-2 text-[11px] text-zinc-600">
        Carrier voice and delivery controls are ephemeral per Voice Lab run; they are not saved as workspace defaults.
      </p>
      {status.isError ? <div className="mt-2"><ErrorNote error={status.error} /></div> : null}
      {test.isError ? <div className="mt-2"><ErrorNote error={test.error} /></div> : null}
    </div>
  )
}

function ProcessingDefaults({ settings, engines }: { settings: SettingsMap; engines: EngineOut[] }) {
  const queryClient = useQueryClient()
  const diarizationProvider = settings['processing.diarization_provider']?.value ?? 'local'
  const defaultAsr = engines.find((engine) => engine.task === 'asr' && engine.is_default)
    ?? engines.find((engine) => engine.task === 'asr' && engine.local)
  const transcriptionProvider = defaultAsr?.local === false ? 'openai' : 'local'
  const localAsr = engines.find((engine) => engine.task === 'asr' && engine.local)
  const openAiAsr = engines.find((engine) => engine.task === 'asr' && !engine.local)
  const openAiFused = engines.find((engine) => engine.task === 'diarize_transcribe' && !engine.local)
  const [draftDiarization, setDraftDiarization] = useState(diarizationProvider)
  const [draftTranscription, setDraftTranscription] = useState(transcriptionProvider)
  const [saved, setSaved] = useState(false)
  const dirty = draftDiarization !== diarizationProvider || draftTranscription !== transcriptionProvider

  useEffect(() => {
    setDraftDiarization(diarizationProvider)
    setDraftTranscription(transcriptionProvider)
  }, [diarizationProvider, transcriptionProvider])

  const setProvider = useMutation({
    mutationFn: () => api.put<{ diarization_provider: string; transcription_provider: string }>(
      '/settings/processing-defaults',
      { diarization_provider: draftDiarization, transcription_provider: draftTranscription },
    ),
    onSuccess: () => {
      setSaved(true)
      void queryClient.invalidateQueries({ queryKey: ['settings'] })
      void queryClient.invalidateQueries({ queryKey: ['engines'] })
    },
  })

  const choice = (
    task: 'diarization' | 'transcription',
    selected: string,
    provider: 'local' | 'openai',
    label: string,
    disabled = false,
  ) => (
    <button
      type="button"
      className={`rounded-lg border px-4 py-3 text-left transition-colors ${selected === provider ? 'border-violet-400/60 bg-violet-400/10 text-violet-200' : 'border-edge bg-ink/50 text-zinc-400 hover:border-zinc-600 hover:text-zinc-200'}`}
      disabled={disabled || setProvider.isPending}
      title={disabled ? 'Configure the OpenAI API key first' : undefined}
      aria-pressed={selected === provider}
      onClick={() => {
        if (task === 'diarization') setDraftDiarization(provider)
        else setDraftTranscription(provider)
        setSaved(false)
      }}
    >
      <span className="block text-sm font-medium">{label}</span>
      <span className="mt-1 block text-[11px] text-zinc-500">{provider === 'local' ? 'Runs on this Studio worker' : 'Uses your configured OpenAI API key'}</span>
    </button>
  )

  return (
    <div className="card grid gap-5 p-4 lg:grid-cols-2">
      <div>
        <div className="mb-2 text-sm font-medium text-zinc-200">Diarization</div>
        <div className="grid grid-cols-2 gap-2">
          {choice('diarization', draftDiarization, 'local', 'Local pyannote')}
          {choice('diarization', draftDiarization, 'openai', 'OpenAI fused API', !openAiFused?.available)}
        </div>
        <p className="mt-2 text-[11px] text-zinc-500">Local runs privately on this machine. OpenAI uses your API key in the cloud and is used when transcription is enabled.</p>
      </div>
      <div>
        <div className="mb-2 text-sm font-medium text-zinc-200">Transcription</div>
        <div className="grid grid-cols-2 gap-2">
          {choice('transcription', draftTranscription, 'local', 'Local faster-whisper', !localAsr?.available)}
          {choice('transcription', draftTranscription, 'openai', 'OpenAI API', !openAiAsr?.available)}
        </div>
        <p className="mt-2 text-[11px] text-zinc-500">Local runs on this machine. OpenAI requires an API key.</p>
        <p className="mt-1 text-[11px] text-zinc-500">This selection is used by standalone transcription and by local-diarization pipelines.</p>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-edge pt-4 lg:col-span-2">
        <div aria-live="polite">
          {dirty ? (
            <span className="rounded-full border border-amber-400/30 bg-amber-400/10 px-2.5 py-1 text-xs text-amber-300">Unsaved changes</span>
          ) : saved ? (
            <span className="rounded-full border border-emerald-400/30 bg-emerald-400/10 px-2.5 py-1 text-xs text-emerald-300">✓ Processing defaults saved</span>
          ) : (
            <span className="text-xs text-zinc-600">No pending changes</span>
          )}
        </div>
        <button className="btn btn-accent" type="button" disabled={!dirty || setProvider.isPending} onClick={() => setProvider.mutate()}>
          {setProvider.isPending ? 'Applying…' : 'Apply processing defaults'}
        </button>
      </div>
      {setProvider.isError ? <div className="lg:col-span-2"><ErrorNote error={setProvider.error} /></div> : null}
    </div>
  )
}

function EngineCard({ engine }: { engine: EngineOut }) {
  const queryClient = useQueryClient()

  const makeDefault = useMutation({
    mutationFn: () =>
      api.put<EngineOut[]>('/engines/default', { task: engine.task, engine_id: engine.id }),
    onSuccess: (data) => {
      queryClient.setQueryData(['engines'], data)
      void queryClient.invalidateQueries({ queryKey: ['settings'] })
    },
  })

  return (
    <div
      className={`card flex flex-col px-4 py-3 ${engine.is_default ? 'border-violet-400/40' : ''}`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium text-zinc-200">{engine.display_name}</span>
        <span className="rounded-sm border border-edge bg-ink px-1.5 py-0.5 text-[10px] text-zinc-400 uppercase">
          {engine.local ? 'Local' : 'API'}
        </span>
        {engine.is_default ? (
          <span className="rounded-sm border border-violet-400/30 bg-violet-400/10 px-1.5 py-0.5 text-[10px] text-violet-300 uppercase">
            Default
          </span>
        ) : null}
      </div>

      <div className="mt-1.5 flex items-center gap-1.5 text-xs">
        <span
          className={`h-1.5 w-1.5 rounded-full ${engine.available ? 'bg-emerald-400' : 'bg-amber-400'}`}
        />
        {engine.available ? (
          <span className="text-emerald-300">Ready</span>
        ) : (
          <span className="text-amber-300">Needs setup{engine.reason ? ` — ${engine.reason}` : ''}</span>
        )}
      </div>

      {engine.description ? (
        <p className="mt-1.5 text-xs text-zinc-500">{engine.description}</p>
      ) : null}

      {engine.guidance.length > 0 ? (
        <ol className="mt-2 list-decimal space-y-1 pl-4 text-xs text-zinc-400">
          {engine.guidance.map((step, i) => (
            <li key={i}>{linkify(step)}</li>
          ))}
        </ol>
      ) : null}

      <div className="mt-auto pt-3">
        {!engine.is_default ? (
          <button
            type="button"
            className="btn"
            disabled={makeDefault.isPending}
            onClick={() => makeDefault.mutate()}
          >
            {makeDefault.isPending ? 'Setting…' : 'Make default'}
          </button>
        ) : (
          <span className="text-[11px] text-zinc-600">Default engine for this task</span>
        )}
      </div>
      {makeDefault.isError ? (
        <div className="mt-2">
          <ErrorNote error={makeDefault.error} />
        </div>
      ) : null}
    </div>
  )
}

export function SettingsPage() {
  const settings = useQuery({
    queryKey: ['settings'],
    queryFn: () => api.get<SettingsMap>('/settings'),
  })

  const engines = useQuery({
    queryKey: ['engines'],
    queryFn: () => api.get<EngineOut[]>('/engines'),
  })

  const byTask = new Map<EngineTask, EngineOut[]>()
  for (const e of engines.data ?? []) {
    const list = byTask.get(e.task) ?? []
    list.push(e)
    byTask.set(e.task, list)
  }
  const tasks = [
    ...TASK_ORDER.filter((t) => byTask.has(t)),
    ...[...byTask.keys()].filter((t) => !TASK_ORDER.includes(t)),
  ]

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader title="System settings" sub="Workspace-wide provider credentials and processing engines." />

      <section className="mb-8">
        <SectionTitle>Processing defaults</SectionTitle>
        {settings.isLoading || engines.isLoading ? (
          <Loading />
        ) : settings.isError ? (
          <ErrorNote error={settings.error} />
        ) : engines.isError ? (
          <ErrorNote error={engines.error} />
        ) : (
          <ProcessingDefaults settings={settings.data ?? {}} engines={engines.data ?? []} />
        )}
      </section>

      <section className="mb-8">
        <SectionTitle>Providers</SectionTitle>
        {settings.isLoading ? (
          <Loading />
        ) : settings.isError ? (
          <ErrorNote error={settings.error} />
        ) : (
          <div className="space-y-3">
            {PROVIDER_KEYS.map((p) => (
              <ProviderField
                key={p.key}
                settingKey={p.key}
                label={p.label}
                help={p.help}
                settings={settings.data ?? {}}
              />
            ))}
            <OpenAiStatusCard />
          </div>
        )}
      </section>

      <section className="mb-10">
        <AdvancedSection id="settings.engines" label="Engine catalog — per-task defaults">
          {engines.isLoading ? (
            <Loading />
          ) : engines.isError ? (
            <ErrorNote error={engines.error} />
          ) : (
            <div className="space-y-6">
              {tasks.map((task) => (
                <div key={task}>
                  <h3 className="mb-2 text-sm font-medium text-zinc-300">
                    {TASK_LABELS[task] ?? task}
                  </h3>
                  <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
                    {(byTask.get(task) ?? []).map((e) => (
                      <EngineCard key={e.id} engine={e} />
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </AdvancedSection>
      </section>
    </div>
  )
}
