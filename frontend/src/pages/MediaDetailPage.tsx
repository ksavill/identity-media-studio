// The media workspace: opening a file lands directly in the segment editor,
// with Overview / Segments & revisions / Voice replacement as sibling tabs.
// The editor tab stays mounted across switches so unsaved edits survive.

import { useRef, useState } from 'react'
import type { RefObject } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, audioUrl, DOWNLOADABLE_KINDS, transcriptExportUrl } from '../lib/api'
import type {
  AssetOut,
  MediaDetailOut,
  RenderOut,
  RevisionOut,
  SegmentsResponse,
  SpeakerOut,
  VoiceProfileOut,
} from '../lib/api'
import { bytesToMB, formatDate, msToClock, shortId } from '../lib/format'
import { StatusChip } from '../components/StatusChip'
import { TranscriptView } from '../components/TranscriptView'
import { Empty, ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { SegmentEditor } from '../editor/SegmentEditor'
import { showToast } from '../lib/toast'

type MediaTab = 'editor' | 'overview' | 'activity' | 'voice'

const MEDIA_TABS: { id: MediaTab; label: string; hint: string }[] = [
  { id: 'editor', label: 'Editor', hint: 'Cut, label and retime' },
  { id: 'overview', label: 'Overview', hint: 'Listen and read' },
  { id: 'activity', label: 'Segments & revisions', hint: 'Assets and history' },
  { id: 'voice', label: 'Voice replacement', hint: 'Create and review renders' },
]

function SpeakerChip({ label, color }: { label: string | null; color: string | null }) {
  if (!label) return <span className="text-zinc-600">–</span>
  const c = color ?? '#71717a'
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium whitespace-nowrap"
      style={{ borderColor: `${c}66`, backgroundColor: `${c}1f`, color: c }}
    >
      <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: c }} />
      {label}
    </span>
  )
}

type StemAuditionKind = 'proxy_wav' | 'vocal_stem' | 'instrumental_stem'

function StemAudition({
  mediaId,
  playerRef,
  hasVocals,
  hasInstrumental,
}: {
  mediaId: string
  playerRef: RefObject<HTMLAudioElement | null>
  hasVocals: boolean
  hasInstrumental: boolean
}) {
  const [source, setSource] = useState<StemAuditionKind>('proxy_wav')
  const choices: { kind: StemAuditionKind; label: string }[] = [
    { kind: 'proxy_wav', label: 'Original' },
    ...(hasVocals ? [{ kind: 'vocal_stem' as const, label: 'Isolated vocals' }] : []),
    ...(hasInstrumental ? [{ kind: 'instrumental_stem' as const, label: 'Instrumental' }] : []),
  ]

  const switchTo = (next: StemAuditionKind) => {
    const player = playerRef.current
    if (!player || source === next) return
    const playhead = player.currentTime
    const wasPlaying = !player.paused
    setSource(next)
    player.src = audioUrl(mediaId, next)
    player.onloadedmetadata = () => {
      player.currentTime = Math.min(playhead, player.duration || playhead)
      if (wasPlaying) void player.play()
      player.onloadedmetadata = null
    }
    player.load()
  }

  return (
    <div className="card px-4 py-3">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-xs font-semibold text-zinc-300">Vocal isolation audition</div>
          <div className="mt-0.5 text-[11px] text-zinc-600">Switch sources without losing your playhead.</div>
        </div>
        <div className="flex overflow-hidden rounded-md border border-edge" role="group" aria-label="Audio source">
          {choices.map((choice) => (
            <button
              key={choice.kind}
              type="button"
              aria-pressed={source === choice.kind}
              className={`border-r border-edge px-3 py-1.5 text-xs last:border-r-0 ${source === choice.kind ? 'bg-violet-400/20 text-violet-200' : 'text-zinc-400 hover:text-zinc-200'}`}
              onClick={() => switchTo(choice.kind)}
            >
              {choice.label}
            </button>
          ))}
        </div>
      </div>
      <audio
        ref={playerRef}
        controls
        preload="none"
        className="w-full"
        src={audioUrl(mediaId, 'proxy_wav')}
      />
      <div className="mt-2 text-[11px] text-zinc-600">
        Transcript jumps use the active source. Stem downloads remain available under Segments &amp; revisions → Assets.
      </div>
    </div>
  )
}

/** A/B player: original vs clone mix, same playhead, instant toggle (PLAN.md §6.1). */
function AbCompare({ mediaId }: { mediaId: string }) {
  const audioRef = useRef<HTMLAudioElement>(null)
  const [side, setSide] = useState<'a' | 'b'>('b')

  const switchTo = (next: 'a' | 'b') => {
    const el = audioRef.current
    if (!el || next === side) return
    const t = el.currentTime
    const wasPlaying = !el.paused
    setSide(next)
    el.src = audioUrl(mediaId, next === 'a' ? 'proxy_wav' : 'clone_mix')
    el.onloadedmetadata = () => {
      el.currentTime = t
      if (wasPlaying) void el.play()
      el.onloadedmetadata = null
    }
    el.load()
  }

  return (
    <div className="card mb-3 flex flex-wrap items-center gap-3 px-4 py-3">
      <span className="text-xs font-semibold text-zinc-300">A/B compare</span>
      <div className="flex overflow-hidden rounded-md border border-edge">
        <button
          type="button"
          className={`px-3 py-1 text-xs ${side === 'a' ? 'bg-violet-400/20 text-violet-200' : 'text-zinc-400 hover:text-zinc-200'}`}
          onClick={() => switchTo('a')}
        >
          A · original
        </button>
        <button
          type="button"
          className={`px-3 py-1 text-xs ${side === 'b' ? 'bg-violet-400/20 text-violet-200' : 'text-zinc-400 hover:text-zinc-200'}`}
          onClick={() => switchTo('b')}
        >
          B · voice-replaced
        </button>
      </div>
      <audio
        ref={audioRef}
        controls
        preload="none"
        className="min-w-64 flex-1"
        src={audioUrl(mediaId, 'clone_mix')}
      />
      <span className="text-[11px] text-zinc-600">toggle keeps the playhead — artifacts become obvious</span>
    </div>
  )
}

interface RenderReport {
  spans_converted?: number
  spans_planned?: [number, number][]
  skipped_short?: [number, number][]
  skipped_overlaps?: [number, number][]
  overlap_policy?: string
}

/** Render QA: the provenance manifest's report, with jump-to-editor for skipped spans. */
function RenderQaCard({ mediaId, render, asset }: { mediaId: string; render: RenderOut; asset: AssetOut }) {
  const meta = asset.meta as { report?: RenderReport; engines?: Record<string, string> }
  const report = meta.report ?? {}
  const skipped = [
    ...(report.skipped_overlaps ?? []).map((s) => ({ span: s, why: 'overlap' })),
    ...(report.skipped_short ?? []).map((s) => ({ span: s, why: 'too short' })),
  ]
  return (
    <div className="card mt-2 px-4 py-3 text-sm">
      <div className="mb-1.5 flex flex-wrap items-center gap-3 text-xs text-zinc-400">
        <span className="font-semibold text-zinc-300">Render QA — {shortId(render.id)}</span>
        <span>{report.spans_converted ?? 0} spans converted</span>
        <span>engines: {Object.values(meta.engines ?? {}).join(' + ') || '–'}</span>
        <span>overlap policy: {report.overlap_policy ?? '–'}</span>
      </div>
      {skipped.length === 0 ? (
        <div className="text-xs text-emerald-300">Nothing skipped — every planned span was converted.</div>
      ) : (
        <div className="space-y-1">
          <div className="text-xs text-amber-300">
            {skipped.length} span(s) skipped — fix them in the editor and re-render:
          </div>
          {skipped.map((s) => (
            <div key={`${s.why}-${s.span[0]}-${s.span[1]}`} className="flex items-center gap-2 text-xs text-zinc-400">
              <span className="mono">
                {msToClock(s.span[0], true)}–{msToClock(s.span[1], true)}
              </span>
              <span className="text-zinc-600">({s.why})</span>
              <Link
                to={`/media/${mediaId}?t=${(s.span[0] / 1000).toFixed(2)}`}
                className="text-violet-300 hover:underline"
              >
                open in editor
              </Link>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function ReplaceVoiceForm({
  mediaId,
  projectId,
  speakers,
  profiles,
}: {
  mediaId: string
  projectId: string
  speakers: SpeakerOut[]
  profiles: VoiceProfileOut[]
}) {
  const queryClient = useQueryClient()
  const [targetSpeakerId, setTargetSpeakerId] = useState('')
  const [voiceProfileId, setVoiceProfileId] = useState('')

  const readyProfiles = profiles.filter((p) => p.status === 'ready')

  const replace = useMutation({
    mutationFn: () =>
      api.post<RenderOut>(`/media/${mediaId}/replace`, {
        target_speaker_id: targetSpeakerId,
        voice_profile_id: voiceProfileId,
        params: {},
      }),
    onSuccess: () => {
      setTargetSpeakerId('')
      setVoiceProfileId('')
      showToast('info', 'Voice replacement render queued')
      void queryClient.invalidateQueries({ queryKey: ['renders', mediaId] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
  })

  return (
    <form
      className="card mb-4 px-4 py-3"
      onSubmit={(e) => {
        e.preventDefault()
        if (targetSpeakerId && voiceProfileId) replace.mutate()
      }}
    >
      <div className="mb-2 text-xs font-semibold text-zinc-300">Replace voice…</div>
      <div className="flex flex-wrap items-end gap-3">
        <div className="w-56">
          <label className="label" htmlFor="rv-speaker">
            Target speaker
          </label>
          <select
            id="rv-speaker"
            className="input"
            value={targetSpeakerId}
            onChange={(e) => setTargetSpeakerId(e.target.value)}
          >
            <option value="">Select speaker…</option>
            {speakers.map((s) => (
              <option key={s.id} value={s.id}>
                {s.label}
              </option>
            ))}
          </select>
        </div>
        <div className="w-56">
          <label className="label" htmlFor="rv-profile">
            Voice profile
          </label>
          <select
            id="rv-profile"
            className="input"
            value={voiceProfileId}
            onChange={(e) => setVoiceProfileId(e.target.value)}
          >
            <option value="">Select profile…</option>
            {readyProfiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>
        <button
          type="submit"
          className="btn btn-accent"
          disabled={!targetSpeakerId || !voiceProfileId || replace.isPending}
        >
          {replace.isPending ? 'Queuing…' : 'Start render'}
        </button>
      </div>
      {readyProfiles.length === 0 ? (
        <p className="mt-2 text-[11px] text-zinc-600">
          No ready voice profiles.{' '}
          <Link to={`/projects/${projectId}/voices`} className="text-violet-300 hover:underline">
            Enroll one on the Voices page
          </Link>{' '}
          (consent + reference sample required).
        </p>
      ) : null}
      {replace.isError ? (
        <div className="mt-2">
          <ErrorNote error={replace.error} />
        </div>
      ) : null}
    </form>
  )
}

export function MediaDetailPage() {
  const params = useParams<{ id: string }>()
  const mediaId = params.id ?? ''
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const [qaFor, setQaFor] = useState<string | null>(null)
  const playerRef = useRef<HTMLAudioElement>(null)

  const media = useQuery({
    queryKey: ['media', mediaId],
    queryFn: () => api.get<MediaDetailOut>(`/media/${mediaId}`),
    enabled: !!mediaId,
  })

  const segments = useQuery({
    queryKey: ['segments', mediaId],
    queryFn: () => api.get<SegmentsResponse>(`/media/${mediaId}/segments`),
    enabled: !!mediaId,
  })

  const revisions = useQuery({
    queryKey: ['revisions', mediaId],
    queryFn: () => api.get<RevisionOut[]>(`/media/${mediaId}/revisions`),
    enabled: !!mediaId,
  })

  const renders = useQuery({
    queryKey: ['renders', mediaId],
    queryFn: () => api.get<RenderOut[]>(`/media/${mediaId}/renders`),
    enabled: !!mediaId,
  })

  const projectId = media.data?.project_id

  const speakers = useQuery({
    queryKey: ['speakers', projectId],
    queryFn: () => api.get<SpeakerOut[]>(`/projects/${projectId}/speakers`),
    enabled: !!projectId,
  })

  const profiles = useQuery({
    queryKey: ['voice-profiles'],
    queryFn: () => api.get<VoiceProfileOut[]>('/voice-profiles'),
  })

  const restore = useMutation({
    mutationFn: (rev: number) => api.post<unknown>(`/media/${mediaId}/revisions/${rev}/restore`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['segments', mediaId] })
      void queryClient.invalidateQueries({ queryKey: ['revisions', mediaId] })
      void queryClient.invalidateQueries({ queryKey: ['media', mediaId] })
    },
  })

  if (media.isLoading) return <Loading />
  if (media.isError) return <ErrorNote error={media.error} />
  const m = media.data
  if (!m) return null

  const hasProxy = m.assets.some((a) => a.kind === 'proxy_wav')
  const hasVocalStem = m.assets.some((a) => a.kind === 'vocal_stem')
  const hasInstrumentalStem = m.assets.some((a) => a.kind === 'instrumental_stem')
  const mediaSpeakers = (speakers.data ?? []).filter((speaker) => speaker.media_file_id === m.id)
  const speakerById = new Map(mediaSpeakers.map((s) => [s.id, s]))
  const profileById = new Map((profiles.data ?? []).map((p) => [p.id, p]))
  const currentRevision = segments.data?.revision ?? null
  const requestedTab = searchParams.get('tab')
  const activeTab: MediaTab = MEDIA_TABS.some((tab) => tab.id === requestedTab)
    ? requestedTab as MediaTab
    : 'editor'
  const tRaw = searchParams.get('t')
  const tParsed = tRaw != null ? Number.parseFloat(tRaw) : Number.NaN
  const initialTimeMs = Number.isFinite(tParsed) && tParsed >= 0 ? Math.round(tParsed * 1000) : undefined

  return (
    <div className="mx-auto max-w-7xl">
      <PageHeader
        title={
          <span className="flex items-center gap-3">
            {m.display_name}
            <StatusChip status={m.status} title={m.error ?? undefined} />
          </span>
        }
        sub={
          <>
            <Link to={`/projects/${m.project_id}`} className="hover:text-violet-300">
              ← Back to library
            </Link>
            <span className="mx-2 text-zinc-700">·</span>
            {msToClock(m.duration_ms)} · {bytesToMB(m.size_bytes)} ·{' '}
            <span className="mono" title={m.sha256}>
              sha256 {m.sha256.slice(0, 16)}
            </span>
            <span className="mx-2 text-zinc-700">·</span>
            {formatDate(m.created_at)}
          </>
        }
      />

      {m.error ? (
        <div className="mb-4">
          <ErrorNote error={m.error} />
        </div>
      ) : null}

      <div className="mb-6 overflow-x-auto border-b border-edge" role="tablist" aria-label="Media workspace sections">
        <div className="flex min-w-max gap-1">
          {MEDIA_TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={activeTab === tab.id}
              aria-controls={`media-panel-${tab.id}`}
              id={`media-tab-${tab.id}`}
              className={`border-b-2 px-4 py-2.5 text-left transition-colors ${
                activeTab === tab.id
                  ? 'border-violet-400 text-zinc-100'
                  : 'border-transparent text-zinc-500 hover:text-zinc-200'
              }`}
              onClick={() => setSearchParams((previous) => {
                const next = new URLSearchParams(previous)
                if (tab.id === 'editor') next.delete('tab')
                else next.set('tab', tab.id)
                return next
              }, { replace: true })}
            >
              <span className="block text-xs font-semibold">{tab.label}</span>
              <span className="block text-[10px] text-zinc-600">{tab.hint}</span>
            </button>
          ))}
        </div>
      </div>

      {/* The editor stays mounted across tab switches so undo history and
          unsaved edits survive an accidental click on another tab. */}
      <div
        role="tabpanel"
        id="media-panel-editor"
        aria-labelledby="media-tab-editor"
        className={activeTab === 'editor' ? '' : 'hidden'}
      >
        <SegmentEditor mediaId={m.id} initialTimeMs={initialTimeMs} />
      </div>

      {activeTab === 'overview' ? <div role="tabpanel" id="media-panel-overview" aria-labelledby="media-tab-overview">
      {/* player */}
      <section className="mb-6">
        {hasProxy ? (
          hasVocalStem || hasInstrumentalStem ? (
            <StemAudition
              mediaId={m.id}
              playerRef={playerRef}
              hasVocals={hasVocalStem}
              hasInstrumental={hasInstrumentalStem}
            />
          ) : (
            <audio ref={playerRef} controls preload="none" className="w-full" src={audioUrl(m.id, 'proxy_wav')} />
          )
        ) : (
          <div className="card px-4 py-3 text-sm text-zinc-500">
            Proxy audio not available yet{m.status === 'ingesting' ? ' — still ingesting.' : '.'}
          </div>
        )}
      </section>

      {/* transcript reading view */}
      {(segments.data?.segments ?? []).some((s) => s.text) ? (
        <section className="mb-6">
          <SectionTitle
            right={(
              <>
                {(['json', 'txt', 'srt'] as const).map((format) => (
                  <a
                    key={format}
                    className="btn text-xs uppercase"
                    href={transcriptExportUrl(m.id, format)}
                    download
                  >
                    {format}
                  </a>
                ))}
              </>
            )}
          >
            Transcript
          </SectionTitle>
          <TranscriptView segments={segments.data?.segments ?? []} playerRef={playerRef} />
        </section>
      ) : null}
      </div> : null}

      {activeTab === 'activity' ? <div role="tabpanel" id="media-panel-activity" aria-labelledby="media-tab-activity">
      {/* assets */}
      <section className="mb-6">
        <SectionTitle>Assets</SectionTitle>
        {m.assets.length === 0 ? (
          <Empty>No assets yet.</Empty>
        ) : (
          <div className="card overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr>
                  <th scope="col" className="th">Kind</th>
                  <th scope="col" className="th">Engine</th>
                  <th scope="col" className="th">Size</th>
                  <th scope="col" className="th">Created</th>
                  <th scope="col" className="th"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {m.assets.map((a) => (
                  <tr key={a.id} className="hover:bg-panel2/60">
                    <td className="td">
                      <span className="mono rounded-sm border border-edge bg-ink px-1.5 py-0.5 text-zinc-300">
                        {a.kind}
                      </span>
                    </td>
                    <td className="td text-zinc-400">
                      {a.engine_id ? (
                        <span>
                          {a.engine_id}
                          {a.engine_version ? (
                            <span className="text-zinc-600"> @ {a.engine_version}</span>
                          ) : null}
                        </span>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td className="td whitespace-nowrap tabular-nums">{bytesToMB(a.size_bytes)}</td>
                    <td className="td whitespace-nowrap text-zinc-500">{formatDate(a.created_at)}</td>
                    <td className="td text-right">
                      {DOWNLOADABLE_KINDS.has(a.kind) ? (
                        <a
                          className="btn"
                          href={a.kind === 'transcript' ? transcriptExportUrl(m.id) : audioUrl(m.id, a.kind)}
                          download
                          title={a.kind === 'transcript' ? 'Download the current revision with the latest speaker labels' : undefined}
                        >
                          Download
                        </a>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* segments */}
      <section className="mb-6">
        <SectionTitle
          right={
            currentRevision ? (
              <span
                className="rounded-full border border-violet-400/25 bg-violet-400/10 px-2 py-0.5 text-[11px] text-violet-300"
                title={currentRevision.note ?? undefined}
              >
                rev {currentRevision.rev} · {currentRevision.author}
                {currentRevision.note ? ` — ${currentRevision.note}` : ''}
              </span>
            ) : null
          }
        >
          Segments
        </SectionTitle>
        {segments.isLoading ? (
          <Loading />
        ) : segments.isError ? (
          <ErrorNote error={segments.error} />
        ) : (segments.data?.segments ?? []).length === 0 ? (
          <Empty>No segments yet — run a diarize or transcribe preset.</Empty>
        ) : (
          <div className="card max-h-96 overflow-auto">
            <table className="w-full border-collapse text-sm">
              <thead className="sticky top-0 bg-panel">
                <tr>
                  <th scope="col" className="th">Start</th>
                  <th scope="col" className="th">End</th>
                  <th scope="col" className="th">Speaker</th>
                  <th scope="col" className="th">Text</th>
                  <th scope="col" className="th">Conf</th>
                  <th scope="col" className="th">Source</th>
                </tr>
              </thead>
              <tbody>
                {(segments.data?.segments ?? []).map((s) => (
                  <tr key={s.id} className="hover:bg-panel2/60">
                    <td className="td font-mono text-xs whitespace-nowrap text-zinc-400 tabular-nums">
                      {msToClock(s.start_ms, true)}
                    </td>
                    <td className="td font-mono text-xs whitespace-nowrap text-zinc-400 tabular-nums">
                      {msToClock(s.end_ms, true)}
                    </td>
                    <td className="td">
                      <SpeakerChip label={s.speaker_label} color={s.speaker_color} />
                    </td>
                    <td className="td max-w-md text-zinc-300">
                      {s.text ?? <span className="text-zinc-600">–</span>}
                    </td>
                    <td className="td whitespace-nowrap text-zinc-500 tabular-nums">
                      {s.confidence != null ? `${Math.round(s.confidence * 100)}%` : '–'}
                    </td>
                    <td className="td text-xs text-zinc-600">{s.source}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* revisions */}
      <section className="mb-6">
        <SectionTitle>Revisions</SectionTitle>
        {restore.isError ? (
          <div className="mb-3">
            <ErrorNote error={restore.error} />
          </div>
        ) : null}
        {revisions.isLoading ? (
          <Loading />
        ) : revisions.isError ? (
          <ErrorNote error={revisions.error} />
        ) : (revisions.data ?? []).length === 0 ? (
          <Empty>No revisions yet.</Empty>
        ) : (
          <div className="card">
            <ul className="divide-y divide-edge/60">
              {(revisions.data ?? []).map((r) => {
                const isCurrent = r.id === m.current_revision_id
                return (
                  <li key={r.id} className="flex items-center gap-3 px-4 py-2">
                    <span className="mono w-14 shrink-0">rev {r.rev}</span>
                    <span className="w-32 shrink-0 truncate text-sm text-zinc-400">{r.author}</span>
                    <span className="min-w-0 flex-1 truncate text-sm text-zinc-500">
                      {r.note || '—'}
                    </span>
                    <span className="shrink-0 text-xs whitespace-nowrap text-zinc-600">
                      {formatDate(r.created_at)}
                    </span>
                    {isCurrent ? (
                      <span className="shrink-0 rounded-full border border-emerald-400/25 bg-emerald-400/10 px-2 py-0.5 text-[11px] text-emerald-300">
                        current
                      </span>
                    ) : (
                      <button
                        type="button"
                        className="btn shrink-0"
                        disabled={restore.isPending}
                        onClick={() => restore.mutate(r.rev)}
                      >
                        Restore
                      </button>
                    )}
                  </li>
                )
              })}
            </ul>
          </div>
        )}
      </section>
      </div> : null}

      {activeTab === 'voice' ? <div role="tabpanel" id="media-panel-voice" aria-labelledby="media-tab-voice">
      {/* renders */}
      <section className="mb-10">
        <SectionTitle>Voice replacement renders</SectionTitle>
        <ReplaceVoiceForm
          mediaId={m.id}
          projectId={m.project_id}
          speakers={mediaSpeakers}
          profiles={profiles.data ?? []}
        />
        {m.assets.some((a) => a.kind === 'clone_mix') ? <AbCompare mediaId={m.id} /> : null}
        {renders.isLoading ? (
          <Loading />
        ) : renders.isError ? (
          <ErrorNote error={renders.error} />
        ) : (renders.data ?? []).length === 0 ? (
          <Empty>No renders yet — choose a speaker and voice profile above to create one.</Empty>
        ) : (
          <div className="card overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr>
                  <th scope="col" className="th">Render</th>
                  <th scope="col" className="th">Status</th>
                  <th scope="col" className="th">Target speaker</th>
                  <th scope="col" className="th">Voice profile</th>
                  <th scope="col" className="th">Created</th>
                  <th scope="col" className="th"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {(renders.data ?? []).map((r) => (
                  <tr key={r.id} className="hover:bg-panel2/60">
                    <td className="td">
                      <span className="mono">{shortId(r.id)}</span>
                    </td>
                    <td className="td">
                      <StatusChip status={r.status} title={r.error ?? undefined} />
                    </td>
                    <td className="td">
                      {(() => {
                        const sp = speakerById.get(r.target_speaker_id)
                        return sp ? (
                          <SpeakerChip label={sp.label} color={sp.color} />
                        ) : (
                          <span className="mono">{shortId(r.target_speaker_id)}</span>
                        )
                      })()}
                    </td>
                    <td className="td text-zinc-300">
                      {profileById.get(r.voice_profile_id)?.name ?? (
                        <span className="mono">{shortId(r.voice_profile_id)}</span>
                      )}
                    </td>
                    <td className="td whitespace-nowrap text-zinc-500">{formatDate(r.created_at)}</td>
                    <td className="td text-right">
                      {r.status === 'succeeded' ? (
                        <span className="flex justify-end gap-1.5">
                          <button
                            type="button"
                            className="btn"
                            onClick={() => setQaFor((prev) => (prev === r.id ? null : r.id))}
                          >
                            QA
                          </button>
                          <a className="btn btn-accent" href={audioUrl(m.id, 'clone_mix')} download>
                            Download mix
                          </a>
                        </span>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {(() => {
          const r = (renders.data ?? []).find((x) => x.id === qaFor)
          const asset = r ? m.assets.find((a) => a.id === r.output_asset_id) : undefined
          return r && asset ? <RenderQaCard mediaId={m.id} render={r} asset={asset} /> : null
        })()}

      </section>
      </div> : null}
    </div>
  )
}
