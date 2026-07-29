import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { ProjectOut, ProjectPipelineSettings } from '../lib/api'
import { useProjectScope } from '../lib/projectScope'
import { AdvancedSection, AdvancedSummaryChip } from '../components/AdvancedSection'
import { ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'

const DEFAULT_PIPELINE: ProjectPipelineSettings = {
  isolate_vocals: false,
  detect_overlaps: true,
  channel_mode: 'auto',
  transcribe: true,
  force_alignment: false,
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
    && a.detect_overlaps === b.detect_overlaps
    && a.channel_mode === b.channel_mode
    && a.transcribe === b.transcribe
    && a.force_alignment === b.force_alignment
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
        sub={<><Link to={`/projects/${projectId}`} className="hover:text-violet-300">{project.name}</Link> / processing defaults</>}
        actions={
          <button
            type="button"
            className="btn btn-accent"
            disabled={!dirty || save.isPending}
            onClick={() => save.mutate()}
          >
            {save.isPending ? 'Saving…' : 'Save defaults'}
          </button>
        }
      />

      <div className="mb-6 rounded-xl border border-sky-400/20 bg-sky-400/5 px-4 py-3 text-xs leading-relaxed text-sky-200/80">
        These are the defaults applied when you press <span className="font-semibold text-sky-100">Process</span> on a file in Media. Files that are already processed stay unchanged until you press <span className="font-semibold text-sky-100">Process again</span>.
      </div>

      <section className="mb-8">
        <SectionTitle>What happens when you process a file</SectionTitle>
        <div className="grid gap-3">
          <OptionalStage
            number={1}
            title="Write the transcript"
            description="Turn speech into text you can read, edit and export."
            enabled={draft.transcribe}
            onToggle={() => setDraft((current) => ({
              ...current,
              transcribe: !current.transcribe,
              force_alignment: current.transcribe ? false : current.force_alignment,
            }))}
          />
          <FixedStage
            number={2}
            title="Find who spoke when"
            description="Every file is analyzed for speakers automatically."
          />
          <OptionalStage
            number={3}
            title="Remove background music & noise"
            description="Adds a separation pass — useful for music beds or noisy rooms."
            enabled={draft.isolate_vocals}
            onToggle={() => setDraft((current) => ({ ...current, isolate_vocals: !current.isolate_vocals }))}
          />
        </div>
      </section>

      <div className="mb-8">
        <AdvancedSection
          id="pipeline.advanced"
          label="Advanced processing options"
          count={5}
          summary={
            <>
              {draft.channel_mode !== 'auto' ? (
                <AdvancedSummaryChip>{draft.channel_mode === 'mixdown' ? 'One mixdown' : 'Per-channel analysis'}</AdvancedSummaryChip>
              ) : null}
              {!draft.detect_overlaps ? <AdvancedSummaryChip>Overlap detection off</AdvancedSummaryChip> : null}
              {draft.speaker_count !== null ? (
                <AdvancedSummaryChip>{draft.speaker_count} speaker{draft.speaker_count === 1 ? '' : 's'}</AdvancedSummaryChip>
              ) : null}
              {draft.language ? (
                <AdvancedSummaryChip>{LANGUAGES.find(([value]) => value === draft.language)?.[1] ?? draft.language}</AdvancedSummaryChip>
              ) : null}
              {draft.force_alignment ? <AdvancedSummaryChip>Refined word timing</AdvancedSummaryChip> : null}
            </>
          }
        >
          <div className="grid gap-5 sm:grid-cols-2">
            <div>
              <label className="mb-5 block">
                <span className="label">Audio channel analysis</span>
                <select
                  className="input"
                  value={draft.channel_mode}
                  onChange={(event) => setDraft((current) => ({
                    ...current,
                    channel_mode: event.target.value as ProjectPipelineSettings['channel_mode'],
                  }))}
                >
                  <option value="auto">Auto (separate 3+ channels)</option>
                  <option value="mixdown">Analyze one mixdown</option>
                  <option value="per_channel">Analyze every channel separately</option>
                </select>
                <span className="mt-1.5 block text-xs leading-relaxed text-zinc-500">
                  Auto preserves familiar stereo behavior and separates multitrack recordings.
                  Choose every channel explicitly for split stereo interviews.
                </span>
              </label>
              <label className="flex cursor-pointer items-start gap-3">
                <input
                  type="checkbox"
                  className="mt-0.5 size-4 accent-violet-500"
                  checked={draft.detect_overlaps}
                  onChange={(event) => setDraft((current) => ({
                    ...current,
                    detect_overlaps: event.target.checked,
                  }))}
                />
                <span>
                  <span className="block text-sm font-medium text-zinc-300">Detect overlapping speakers</span>
                  <span className="mt-1 block text-xs leading-relaxed text-zinc-500">
                    Preserve concurrent speaker activity as explicit review evidence instead of forcing every moment onto one exclusive speaker rail.
                  </span>
                </span>
              </label>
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
                {!fixedSpeakers ? (
                  <span className="mt-1.5 block text-xs text-zinc-600">Turn on &ldquo;Use a fixed speaker count&rdquo; to set this.</span>
                ) : null}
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
                {!draft.transcribe ? (
                  <span className="mt-1.5 block text-xs text-zinc-600">Enable &ldquo;Write the transcript&rdquo; to choose a language.</span>
                ) : null}
              </label>
              <p className="mt-2 text-xs leading-relaxed text-zinc-500">
                Automatic detection is safest for mixed-language projects. A fixed language can improve speed and accuracy when every file uses the same language.
              </p>
              <label className="mt-4 flex cursor-pointer items-start gap-3">
                <input
                  type="checkbox"
                  className="mt-0.5 size-4 accent-violet-500"
                  disabled={!draft.transcribe}
                  checked={draft.force_alignment}
                  onChange={(event) => setDraft((current) => ({
                    ...current,
                    force_alignment: event.target.checked,
                  }))}
                />
                <span>
                  <span className="block text-sm font-medium text-zinc-300">Refine word timing acoustically</span>
                  <span className="mt-1 block text-xs leading-relaxed text-zinc-500">
                    Run the selected alignment provider after transcription for precise word-level seeking and captions. This adds processing time and currently supports English with the bundled local provider.
                  </span>
                  {!draft.transcribe ? (
                    <span className="mt-1 block text-xs text-zinc-600">Enable &ldquo;Write the transcript&rdquo; to refine word timing.</span>
                  ) : null}
                </span>
              </label>
            </div>
          </div>
        </AdvancedSection>
      </div>

      <div className="flex flex-wrap items-center gap-3 border-t border-edge pt-5">
        <button type="button" className="btn" disabled={sameSettings(draft, DEFAULT_PIPELINE) || save.isPending} onClick={() => setDraft(DEFAULT_PIPELINE)}>
          Reset defaults
        </button>
        {save.isSuccess && !dirty ? <span className="text-xs text-emerald-300">Defaults saved</span> : null}
      </div>
      {save.isError ? <div className="mt-4"><ErrorNote error={save.error} /></div> : null}
    </div>
  )
}
