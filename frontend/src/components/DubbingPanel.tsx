import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { API_BASE, DEFAULT_SPEECH_CONTROLS, api } from '../lib/api'
import type {
  AssetOut,
  DubbingAssignmentIn,
  DubbingPreflightOut,
  DubbingRenderOut,
  SegmentOut,
  SpeechControls,
  SpeakerOut,
  VoiceProfileOut,
} from '../lib/api'
import { ErrorNote } from './bits'
import { StatusChip } from './StatusChip'
import { formatDate } from '../lib/format'
import { showToast } from '../lib/toast'
import { SpeechControlsPanel } from './SpeechControlsPanel'
import type { VoiceLabStatusOut } from '../lib/api'

const CARRIER_VOICES = ['marin', 'cedar', 'coral', 'sage', 'verse', 'alloy']

export function DubbingPanel({
  mediaId,
  segments,
  speakers,
  profiles,
  translations,
  hasInstrumental,
}: {
  mediaId: string
  segments: SegmentOut[]
  speakers: SpeakerOut[]
  profiles: VoiceProfileOut[]
  translations: AssetOut[]
  hasInstrumental: boolean
}) {
  const queryClient = useQueryClient()
  const [translationAssetId, setTranslationAssetId] = useState(
    translations[0]?.id ?? '',
  )
  const [assignments, setAssignments] = useState<Record<string, {
    voice_profile_id: string
    carrier_voice: string
  }>>({})
  const [backgroundMode, setBackgroundMode] = useState<'instrumental' | 'dub_only'>(
    hasInstrumental ? 'instrumental' : 'dub_only',
  )
  const [instructions, setInstructions] = useState(
    'Speak naturally and preserve the intent, pacing, and emotional register of the source.',
  )
  const [speechControls, setSpeechControls] = useState<SpeechControls>(
    DEFAULT_SPEECH_CONTROLS,
  )
  const translatedSpeakerIds = useMemo(
    () => Array.from(new Set(
      segments
        .filter((segment) => Boolean(segment.text?.trim()) && segment.speaker_id)
        .map((segment) => segment.speaker_id as string),
    )),
    [segments],
  )
  const speakerMap = useMemo(
    () => new Map(speakers.map((speaker) => [speaker.id, speaker])),
    [speakers],
  )
  const readyProfiles = useMemo(
    () => profiles.filter((profile) => (
      profile.status === 'ready' && Boolean(profile.identity_id) && Boolean(profile.engine_id)
    )),
    [profiles],
  )
  const speakerSignature = translatedSpeakerIds.join(',')
  const profileSignature = readyProfiles.map((profile) => (
    `${profile.id}:${profile.global_speaker_id ?? ''}`
  )).join(',')

  useEffect(() => {
    setAssignments((current) => {
      const next: typeof current = {}
      for (const speakerId of translatedSpeakerIds) {
        const speaker = speakerMap.get(speakerId)
        const preferred = readyProfiles.find((profile) => (
          profile.global_speaker_id
          && profile.global_speaker_id === speaker?.global_speaker_id
        ))
        next[speakerId] = current[speakerId] ?? {
          voice_profile_id: preferred?.id ?? '',
          carrier_voice: 'marin',
        }
      }
      return next
    })
  // Signatures intentionally make identity/profile membership, not array references,
  // the reset boundary.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [speakerSignature, profileSignature])

  useEffect(() => {
    if (!translations.some((asset) => asset.id === translationAssetId)) {
      setTranslationAssetId(translations[0]?.id ?? '')
    }
  }, [translationAssetId, translations])

  const renders = useQuery({
    queryKey: ['dubbing-renders', mediaId],
    queryFn: () => api.get<DubbingRenderOut[]>(
      `/media/${mediaId}/dubbing-renders`,
    ),
    refetchInterval: 5_000,
  })
  const voiceLabStatus = useQuery({
    queryKey: ['voice-lab-status'],
    queryFn: () => api.get<VoiceLabStatusOut>('/voice-lab/status'),
  })
  const requestBody = () => ({
    translation_asset_id: translationAssetId,
    assignments: translatedSpeakerIds.map<DubbingAssignmentIn>((speakerId) => ({
      speaker_id: speakerId,
      voice_profile_id: assignments[speakerId]?.voice_profile_id ?? '',
      carrier_voice: assignments[speakerId]?.carrier_voice ?? 'marin',
    })),
    background_mode: backgroundMode,
    background_gain: 1,
    dialogue_gain: 1,
    instructions,
    speech_controls: speechControls,
    tts_engine: null,
  })
  const preflight = useMutation({
    mutationFn: () => api.post<DubbingPreflightOut>(
      `/media/${mediaId}/dubbing/preflight`,
      requestBody(),
    ),
  })
  const createRender = useMutation({
    mutationFn: () => api.post<DubbingRenderOut>(
      `/media/${mediaId}/dubbing-renders`,
      requestBody(),
    ),
    onSuccess: (render) => {
      showToast('ok', 'Dubbing render created')
      preflight.reset()
      queryClient.setQueryData<DubbingRenderOut[]>(
        ['dubbing-renders', mediaId],
        (current = []) => [render, ...current.filter((item) => item.id !== render.id)],
      )
    },
  })
  const execute = useMutation({
    mutationFn: (renderId: string) => api.post<DubbingRenderOut>(
      `/dubbing-renders/${renderId}/execute`,
      {},
    ),
    onSuccess: () => {
      showToast('info', 'Dubbing render queued')
      void queryClient.invalidateQueries({ queryKey: ['dubbing-renders', mediaId] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
  })
  const complete = Boolean(
    translationAssetId
    && translatedSpeakerIds.length
    && translatedSpeakerIds.every((speakerId) => (
      assignments[speakerId]?.voice_profile_id
    )),
  )

  if (!translations.length) return null
  return (
    <div className="card mt-3 px-4 py-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="text-xs font-semibold text-zinc-300">
            Multilingual dubbing
          </div>
          <div className="mt-1 max-w-3xl text-[11px] leading-relaxed text-zinc-600">
            Bind every translated source speaker to a ready voice profile. Studio freezes
            the translation, voice profiles, project pronunciation dictionary, background,
            and timing plan into the render input.
          </div>
        </div>
      </div>

      <div className="mt-4 grid gap-3 md:grid-cols-2">
        <label>
          <span className="label">Aligned translation</span>
          <select
            className="input"
            value={translationAssetId}
            onChange={(event) => {
              setTranslationAssetId(event.target.value)
              preflight.reset()
            }}
          >
            {translations.map((asset) => (
              <option key={asset.id} value={asset.id}>
                {String(asset.meta.source_language ?? '').toUpperCase()} →{' '}
                {String(asset.meta.target_language ?? '').toUpperCase()} ·{' '}
                {Number(asset.meta.translated_segment_count ?? 0)} segments
              </option>
            ))}
          </select>
        </label>
        <label>
          <span className="label">Background</span>
          <select
            className="input"
            value={backgroundMode}
            onChange={(event) => {
              setBackgroundMode(event.target.value as 'instrumental' | 'dub_only')
              preflight.reset()
            }}
          >
            <option value="dub_only">Dub-only mix</option>
            <option value="instrumental" disabled={!hasInstrumental}>
              Isolated instrumental/background{hasInstrumental ? '' : ' · unavailable'}
            </option>
          </select>
        </label>
      </div>

      <div className="mt-4 space-y-2">
        <div className="text-[10px] font-semibold uppercase tracking-wide text-zinc-500">
          Source identity → voice
        </div>
        {translatedSpeakerIds.map((speakerId) => {
          const speaker = speakerMap.get(speakerId)
          const exactProfiles = readyProfiles.filter((profile) => (
            profile.global_speaker_id
            && profile.global_speaker_id === speaker?.global_speaker_id
          ))
          const options = exactProfiles.length ? exactProfiles : readyProfiles
          return (
            <div
              key={speakerId}
              className="grid items-end gap-2 rounded-md border border-edge bg-ink/30 p-3 md:grid-cols-[1fr_1.3fr_9rem]"
            >
              <div>
                <div className="text-sm font-medium text-zinc-200">
                  {speaker?.label ?? speakerId.slice(0, 8)}
                </div>
                <div className="mt-1 text-[10px] text-zinc-600">
                  {speaker?.global_speaker_id
                    ? 'confirmed workspace speaker'
                    : 'identity link required by preflight'}
                </div>
              </div>
              <label>
                <span className="label">Voice profile</span>
                <select
                  className="input"
                  value={assignments[speakerId]?.voice_profile_id ?? ''}
                  onChange={(event) => {
                    setAssignments({
                      ...assignments,
                      [speakerId]: {
                        voice_profile_id: event.target.value,
                        carrier_voice: assignments[speakerId]?.carrier_voice ?? 'marin',
                      },
                    })
                    preflight.reset()
                  }}
                >
                  <option value="">Select voice profile…</option>
                  {options.map((profile) => (
                    <option key={profile.id} value={profile.id}>{profile.name}</option>
                  ))}
                </select>
              </label>
              <label>
                <span className="label">Carrier</span>
                <select
                  className="input"
                  value={assignments[speakerId]?.carrier_voice ?? 'marin'}
                  onChange={(event) => {
                    setAssignments({
                      ...assignments,
                      [speakerId]: {
                        voice_profile_id: assignments[speakerId]?.voice_profile_id ?? '',
                        carrier_voice: event.target.value,
                      },
                    })
                    preflight.reset()
                  }}
                >
                  {CARRIER_VOICES.map((voice) => (
                    <option key={voice} value={voice}>{voice}</option>
                  ))}
                </select>
              </label>
            </div>
          )
        })}
      </div>

      <div className="mt-3">
        <SpeechControlsPanel
          capabilities={voiceLabStatus.data?.tts_control_capabilities}
          value={speechControls}
          onChange={(next) => {
            setSpeechControls(next)
            preflight.reset()
          }}
          pronunciationDetail="The current project dictionary revision is frozen with this dubbing request."
        />
      </div>

      <div className="mt-3">
        <label>
          <span className="label">Additional delivery instructions · instruction-guided</span>
          <input
            className="input"
            maxLength={1000}
            value={instructions}
            onChange={(event) => {
              setInstructions(event.target.value)
              preflight.reset()
            }}
          />
        </label>
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button
          type="button"
          className="btn"
          disabled={!complete || preflight.isPending}
          onClick={() => preflight.mutate()}
        >
          {preflight.isPending ? 'Checking…' : 'Run exact-input preflight'}
        </button>
        <button
          type="button"
          className="btn btn-accent"
          disabled={!complete || !preflight.data?.ready || createRender.isPending}
          onClick={() => createRender.mutate()}
        >
          {createRender.isPending ? 'Creating…' : 'Create render'}
        </button>
        <span className="text-[10px] text-zinc-600">
          Preflight is invalidated by any control change.
        </span>
      </div>
      {preflight.data ? (
        <div className={`mt-3 rounded-md border p-3 text-xs ${
          preflight.data.ready
            ? 'border-emerald-400/20 bg-emerald-400/5 text-emerald-200'
            : 'border-red-400/20 bg-red-400/5 text-red-200'
        }`}>
          {preflight.data.ready ? (
            <>
              Ready · {preflight.data.translated_segment_count} aligned segments ·{' '}
              dictionary r{preflight.data.pronunciation_revision} ·{' '}
              <span className="mono">{preflight.data.input_hash?.slice(0, 12)}</span>
              {preflight.data.warnings.map((warning) => (
                <div key={warning} className="mt-1 text-amber-300">{warning}</div>
              ))}
            </>
          ) : preflight.data.blockers.map((blocker) => (
            <div key={blocker}>• {blocker}</div>
          ))}
        </div>
      ) : null}
      {preflight.isError ? <div className="mt-3"><ErrorNote error={preflight.error} /></div> : null}
      {createRender.isError ? <div className="mt-3"><ErrorNote error={createRender.error} /></div> : null}

      {(renders.data ?? []).length ? (
        <div className="mt-5 space-y-2 border-t border-edge pt-4">
          <div className="text-[10px] font-semibold uppercase tracking-wide text-zinc-500">
            Dubbing requests
          </div>
          {(renders.data ?? []).map((render) => {
            const executable = ['pending', 'failed'].includes(render.status)
              && !render.job?.status?.match(/queued|running/)
            return (
              <div
                key={render.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-edge bg-ink/30 px-3 py-3"
              >
                <div>
                  <div className="flex flex-wrap items-center gap-2 text-xs text-zinc-300">
                    <span>{render.target_language.toUpperCase()}</span>
                    <StatusChip status={render.status} />
                    <span className="mono text-zinc-600">{render.input_hash.slice(0, 10)}</span>
                  </div>
                  <div className="mt-1 text-[10px] text-zinc-600">
                    {render.voice_assignments.length} identities · {formatDate(render.created_at)}
                    {render.job?.progress_message ? ` · ${render.job.progress_message}` : ''}
                  </div>
                  {render.output_asset_id ? (
                    <div className="mt-1 text-[10px] text-amber-200">
                      Synthetic audio · in-band marked · disclosure required
                    </div>
                  ) : null}
                  {render.error ? <div className="mt-1 text-[10px] text-red-300">{render.error}</div> : null}
                </div>
                <div className="flex gap-2">
                  {executable ? (
                    <button
                      type="button"
                      className="btn btn-accent text-xs"
                      disabled={execute.isPending}
                      onClick={() => execute.mutate(render.id)}
                    >
                      Queue render
                    </button>
                  ) : null}
                  {render.output_asset_id ? (
                    <a
                      className="btn text-xs"
                      href={`${API_BASE}/assets/${render.output_asset_id}/download`}
                      download
                    >
                      Download dub
                    </a>
                  ) : null}
                </div>
              </div>
            )
          })}
        </div>
      ) : null}
      {renders.isError ? <div className="mt-3"><ErrorNote error={renders.error} /></div> : null}
      {execute.isError ? <div className="mt-3"><ErrorNote error={execute.error} /></div> : null}
    </div>
  )
}
