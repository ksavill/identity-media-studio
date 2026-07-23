import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { ProjectOut, ProjectPipelineSettings } from '../lib/api'
import { useProjectScope } from '../lib/projectScope'
import { ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'

const DEFAULT_PIPELINE: ProjectPipelineSettings = {
  isolate_vocals: false,
  transcribe: false,
  speaker_count: null,
  language: null,
}

const LANGUAGES = [
  ['', 'Detect automatically'],
  ['en', 'English'],
  ['es', 'Spanish'],
  ['fr', 'French'],
  ['de', 'German'],
  ['it', 'Italian'],
  ['pt', 'Portuguese'],
  ['ja', 'Japanese'],
  ['ko', 'Korean'],
  ['zh', 'Chinese'],
] as const

function FixedStage({ number, title, description }: { number: number; title: string; description: string }) {
  return (
    <div className="card flex items-center gap-4 p-4">
      <span className="flex size-8 shrink-0 items-center justify-center rounded-full border border-violet-400/30 bg-violet-400/10 text-xs font-semibold text-violet-300">
        {number}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-medium text-zinc-200">{title}</span>
        <span className="mt-0.5 block text-xs leading-relaxed text-zinc-500">{description}</span>
      </span>
      <span className="rounded-full border border-violet-400/25 bg-violet-400/10 px-2.5 py-1 text-[10px] font-semibold tracking-wider text-violet-300 uppercase">
        Always
      </span>
    </div>
  )
}

function OptionalStage({
  number,
  title,
  description,
  enabled,
  onToggle,
}: {
  number: number
  title: string
  description: string
  enabled: boolean
  onToggle(): void
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={enabled}
      className={`card flex w-full items-center gap-4 p-4 text-left transition-colors ${enabled ? 'border-violet-400/35 bg-violet-400/5' : 'hover:border-edge2'}`}
      onClick={onToggle}
    >
      <span className={`flex size-8 shrink-0 items-center justify-center rounded-full border text-xs font-semibold ${enabled ? 'border-violet-400/35 bg-violet-400/15 text-violet-300' : 'border-edge2 bg-panel2 text-zinc-500'}`}>
        {number}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-medium text-zinc-200">{title}</span>
        <span className="mt-0.5 block text-xs leading-relaxed text-zinc-500">{description}</span>
      </span>
      <span className={`relative h-6 w-11 shrink-0 rounded-full border transition-colors ${enabled ? 'border-violet-400/50 bg-violet-500' : 'border-edge2 bg-ink'}`} aria-hidden="true">
        <span className={`absolute top-0.5 size-4.5 rounded-full bg-white shadow transition-transform ${enabled ? 'translate-x-5' : 'translate-x-0.5'}`} />
      </span>
    </button>
  )
}

function sameSettings(a: ProjectPipelineSettings, b: ProjectPipelineSettings): boolean {
  return a.isolate_vocals === b.isolate_vocals
    && a.transcribe === b.transcribe
    && a.speaker_count === b.speaker_count
    && a.language === b.language
}

export function ProjectPipelinePage() {
  const { projectId, project, isLoading: projectLoading } = useProjectScope()
  const queryClient = useQueryClient()
  const [draft, setDraft] = useState<ProjectPipelineSettings>(DEFAULT_PIPELINE)

  const settings = useQuery({
    queryKey: ['project-pipeline', projectId],
    queryFn: () => api.get<ProjectPipelineSettings>(`/projects/${projectId}/pipeline`),
    enabled: !!projectId,
  })

  useEffect(() => {
    if (settings.data) setDraft(settings.data)
  }, [settings.data])

  const save = useMutation({
    mutationFn: () => api.put<ProjectPipelineSettings>(`/projects/${projectId}/pipeline`, draft),
    onSuccess: (updated) => {
      setDraft(updated)
      queryClient.setQueryData(['project-pipeline', projectId], updated)
      queryClient.setQueryData<ProjectOut>(['project', projectId], (current) => current ? {
        ...current,
        settings: { ...current.settings, pipeline: updated },
      } : current)
    },
  })

  if (projectLoading || settings.isLoading) return <Loading />
  if (!projectId || !project) return <ErrorNote error="Project not found." />
  if (settings.isError) return <ErrorNote error={settings.error} />

  const saved = settings.data ?? DEFAULT_PIPELINE
  const dirty = !sameSettings(draft, saved)
  const fixedSpeakers = draft.speaker_count !== null

  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        title="Pipeline"
        sub={<><Link to={`/projects/${projectId}`} className="hover:text-violet-300">{project.name}</Link> / defaults for new processing runs</>}
        actions={
          <button
            type="button"
            className="btn btn-accent"
            disabled={!dirty || save.isPending}
            onClick={() => save.mutate()}
          >
            {save.isPending ? 'Saving…' : 'Save pipeline'}
          </button>
        }
      />

      <div className="mb-6 rounded-xl border border-sky-400/20 bg-sky-400/5 px-4 py-3 text-xs leading-relaxed text-sky-200/80">
        These defaults apply when you choose <span className="font-semibold text-sky-100">Run diarization pipeline</span> in the Library. Existing revisions are not changed until you explicitly run the pipeline again.
      </div>

      <section className="mb-8">
        <SectionTitle>Pipeline stages</SectionTitle>
        <div className="grid gap-3">
          <OptionalStage
            number={1}
            title="Isolate vocals"
            description="Create vocal and instrumental stems first, then diarize the cleaner vocal stem. This takes longer but can help with music-heavy recordings."
            enabled={draft.isolate_vocals}
            onToggle={() => setDraft((current) => ({ ...current, isolate_vocals: !current.isolate_vocals }))}
          />
          <FixedStage
            number={2}
            title="Diarize speakers"
            description="Detect who spoke when and create editable speaker segments. This is the required core of every pipeline run."
          />
          <OptionalStage
            number={3}
            title="Generate transcript"
            description="Transcribe speech after diarization succeeds and attach the text to its speaker segments."
            enabled={draft.transcribe}
            onToggle={() => setDraft((current) => ({ ...current, transcribe: !current.transcribe }))}
          />
        </div>
      </section>

      <section className="mb-8">
        <SectionTitle>Detection defaults</SectionTitle>
        <div className="card grid gap-5 p-5 sm:grid-cols-2">
          <div>
            <label className="flex cursor-pointer items-start gap-3">
              <input
                type="checkbox"
                className="mt-0.5 size-4 accent-violet-500"
                checked={fixedSpeakers}
                onChange={(event) => setDraft((current) => ({
                  ...current,
                  speaker_count: event.target.checked ? 2 : null,
                }))}
              />
              <span>
                <span className="block text-sm font-medium text-zinc-300">Use a fixed speaker count</span>
                <span className="mt-1 block text-xs leading-relaxed text-zinc-500">Leave this off when the number of speakers varies between files.</span>
              </span>
            </label>
            <label className="mt-4 block max-w-44">
              <span className="label">Expected speakers</span>
              <input
                type="number"
                className="input"
                min={1}
                max={100}
                disabled={!fixedSpeakers}
                value={draft.speaker_count ?? 2}
                onChange={(event) => {
                  const value = Math.max(1, Math.min(100, Number(event.target.value) || 1))
                  setDraft((current) => ({ ...current, speaker_count: value }))
                }}
              />
            </label>
          </div>

          <div>
            <label className="block">
              <span className="label">Transcript language</span>
              <select
                className="input"
                disabled={!draft.transcribe}
                value={draft.language ?? ''}
                onChange={(event) => setDraft((current) => ({
                  ...current,
                  language: event.target.value || null,
                }))}
              >
                {LANGUAGES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <p className="mt-2 text-xs leading-relaxed text-zinc-500">
              Automatic detection is safest for mixed-language projects. A fixed language can improve speed and accuracy when every file uses the same language.
            </p>
          </div>
        </div>
      </section>

      <div className="flex flex-wrap items-center gap-3 border-t border-edge pt-5">
        <button type="button" className="btn btn-accent" disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? 'Saving…' : 'Save pipeline'}
        </button>
        <button type="button" className="btn" disabled={sameSettings(draft, DEFAULT_PIPELINE) || save.isPending} onClick={() => setDraft(DEFAULT_PIPELINE)}>
          Reset defaults
        </button>
        {save.isSuccess && !dirty ? <span className="text-xs text-emerald-300">Pipeline saved</span> : null}
      </div>
      {save.isError ? <div className="mt-4"><ErrorNote error={save.error} /></div> : null}
    </div>
  )
}
