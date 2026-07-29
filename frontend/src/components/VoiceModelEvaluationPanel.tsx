import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { API_BASE, api, voiceLabAudioUrl } from '../lib/api'
import type {
  ProjectOut,
  VoiceModelCandidateRating,
  VoiceModelEvaluationOut,
  VoiceModelRatingDimension,
  VoiceProfileOut,
} from '../lib/api'
import { formatDate } from '../lib/format'
import { showToast } from '../lib/toast'
import { Empty, ErrorNote, Loading, SectionTitle } from './bits'
import { StatusChip } from './StatusChip'

const DIMENSIONS: { key: VoiceModelRatingDimension; label: string }[] = [
  { key: 'naturalness', label: 'Natural' },
  { key: 'intelligibility', label: 'Intelligible' },
  { key: 'identity_similarity', label: 'Identity' },
  { key: 'artifact_freedom', label: 'Artifact-free' },
  { key: 'timing', label: 'Timing' },
]

function defaultRating(label: string): VoiceModelCandidateRating {
  return {
    label,
    naturalness: 3,
    intelligibility: 3,
    identity_similarity: 3,
    artifact_freedom: 3,
    timing: 3,
  }
}

function numberMetric(metrics: Record<string, unknown>, key: string, digits = 2) {
  const value = metrics[key]
  return typeof value === 'number' ? value.toFixed(digits) : '—'
}

function EvaluationCard({
  evaluation,
}: {
  evaluation: VoiceModelEvaluationOut
}) {
  const queryClient = useQueryClient()
  const [ratings, setRatings] = useState<VoiceModelCandidateRating[]>(() =>
    evaluation.my_rating?.ratings
    ?? evaluation.candidates.map((candidate) => defaultRating(candidate.label)),
  )
  const [preferredLabel, setPreferredLabel] = useState(
    evaluation.my_rating?.preferred_label ?? 'TIE',
  )
  const [note, setNote] = useState(evaluation.my_rating?.note ?? '')

  useEffect(() => {
    setRatings(
      evaluation.my_rating?.ratings
      ?? evaluation.candidates.map((candidate) => defaultRating(candidate.label)),
    )
    setPreferredLabel(evaluation.my_rating?.preferred_label ?? 'TIE')
    setNote(evaluation.my_rating?.note ?? '')
  }, [evaluation.candidates, evaluation.id, evaluation.my_rating])

  const rate = useMutation({
    mutationFn: () => api.put<VoiceModelEvaluationOut>(
      `/voice-model-evaluations/${evaluation.id}/rating`,
      {
        ratings,
        preferred_label: preferredLabel,
        note: note.trim(),
      },
    ),
    onSuccess: () => {
      showToast('ok', 'Blind voice-model rating saved')
      void queryClient.invalidateQueries({ queryKey: ['voice-model-evaluations'] })
    },
  })
  const reveal = useMutation({
    mutationFn: () => api.post<VoiceModelEvaluationOut>(
      `/voice-model-evaluations/${evaluation.id}/reveal`,
    ),
    onSuccess: () => {
      showToast('info', 'Candidate model identities revealed')
      void queryClient.invalidateQueries({ queryKey: ['voice-model-evaluations'] })
    },
  })
  const ready = evaluation.status === 'ready'

  return (
    <article className="card overflow-hidden">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-edge px-4 py-3">
        <div>
          <div className="font-medium text-zinc-200">{evaluation.name}</div>
          <div className="mt-0.5 text-[11px] text-zinc-600">
            {formatDate(evaluation.created_at)} · {evaluation.candidates.length} exact-input candidates · hash {evaluation.input_hash.slice(0, 10)}
          </div>
        </div>
        <div className="flex items-center gap-2">
          <StatusChip status={evaluation.status} />
          <span className={`rounded border px-2 py-0.5 text-[10px] font-semibold uppercase ${evaluation.revealed_at ? 'border-amber-400/30 text-amber-300' : 'border-violet-400/30 text-violet-300'}`}>
            {evaluation.revealed_at ? 'revealed' : 'blind'}
          </span>
        </div>
      </div>

      <div className="grid gap-3 p-4 lg:grid-cols-2">
        {evaluation.candidates.map((candidate) => {
          const rating = ratings.find((row) => row.label === candidate.label)
            ?? defaultRating(candidate.label)
          const aggregate = evaluation.aggregate.candidates[candidate.label]
          return (
            <section key={candidate.id} className="rounded-md border border-edge bg-ink/35 p-3">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <span className="text-lg font-semibold text-violet-200">Candidate {candidate.label}</span>
                  {evaluation.revealed_at ? (
                    <div className="text-xs text-amber-200">
                      {candidate.profile_name} · {candidate.engine_id}
                    </div>
                  ) : (
                    <div className="text-[10px] text-zinc-600">Model identity withheld</div>
                  )}
                </div>
                <StatusChip status={candidate.status} />
              </div>
              {candidate.status === 'succeeded' ? (
                <audio
                  className="mt-3 h-9 w-full"
                  controls
                  preload="none"
                  src={voiceLabAudioUrl(candidate.render_id, 'output')}
                >
                  <track kind="captions" />
                </audio>
              ) : candidate.error ? (
                <p className="mt-2 text-xs text-red-300">{candidate.error}</p>
              ) : (
                <p className="mt-2 text-xs text-zinc-600">Rendering the shared carrier…</p>
              )}
              <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-zinc-600">
                <span>{numberMetric(candidate.automated_metrics, 'duration_seconds')}s</span>
                <span>RMS {numberMetric(candidate.automated_metrics, 'rms_dbfs')} dBFS</span>
                <span>peak {numberMetric(candidate.automated_metrics, 'peak_dbfs')} dBFS</span>
                <span>clip {numberMetric(candidate.automated_metrics, 'clipping_fraction', 5)}</span>
                <span>WER {numberMetric(candidate.automated_metrics, 'wer', 3)}</span>
                <span>voice cosine {numberMetric(candidate.automated_metrics, 'voice_similarity', 3)}</span>
              </div>
              <p className="mt-1 text-[10px] text-zinc-700">
                Technical evidence only; listen before rating perceptual quality.
              </p>
              <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-5 lg:grid-cols-2 xl:grid-cols-5">
                {DIMENSIONS.map((dimension) => (
                  <label key={dimension.key} className="text-[10px] text-zinc-500">
                    {dimension.label}
                    <select
                      className="input mt-1 py-1 text-xs"
                      value={rating[dimension.key]}
                      disabled={!ready || rate.isPending || Boolean(evaluation.revealed_at)}
                      onChange={(event) => {
                        const value = Number(event.target.value)
                        setRatings((current) => current.map((row) =>
                          row.label === candidate.label
                            ? { ...row, [dimension.key]: value }
                            : row,
                        ))
                      }}
                    >
                      {[1, 2, 3, 4, 5].map((value) => (
                        <option key={value} value={value}>{value}</option>
                      ))}
                    </select>
                  </label>
                ))}
              </div>
              {aggregate?.overall != null ? (
                <div className="mt-2 text-[11px] text-zinc-500">
                  Aggregate {aggregate.overall.toFixed(2)}/5 · preferred by {aggregate.preference_count}
                </div>
              ) : null}
            </section>
          )
        })}
      </div>

      <div className="border-t border-edge px-4 py-3">
        <div className="grid gap-3 sm:grid-cols-[12rem_1fr_auto]">
          <label>
            <span className="label">Preferred result</span>
            <select
              className="input mt-1"
              value={preferredLabel}
              disabled={!ready || rate.isPending || Boolean(evaluation.revealed_at)}
              onChange={(event) => setPreferredLabel(event.target.value)}
            >
              <option value="TIE">Tie / no preference</option>
              {evaluation.candidates.map((candidate) => (
                <option key={candidate.id} value={candidate.label}>Candidate {candidate.label}</option>
              ))}
            </select>
          </label>
          <label>
            <span className="label">Listening note</span>
            <input
              className="input mt-1"
              maxLength={4_000}
              value={note}
              disabled={!ready || rate.isPending || Boolean(evaluation.revealed_at)}
              onChange={(event) => setNote(event.target.value)}
              placeholder="Passage, artifact, pronunciation, or listening conditions"
            />
          </label>
          <div className="flex items-end gap-2">
            <button
              type="button"
              className="btn btn-accent"
              disabled={!ready || rate.isPending || Boolean(evaluation.revealed_at)}
              onClick={() => rate.mutate()}
            >
              {rate.isPending ? 'Saving…' : evaluation.my_rating ? 'Update rating' : 'Save blind rating'}
            </button>
            {!evaluation.revealed_at ? (
              <button
                type="button"
                className="btn"
                disabled={reveal.isPending || !evaluation.my_rating}
                onClick={() => reveal.mutate()}
              >
                {reveal.isPending ? 'Revealing…' : 'Reveal models'}
              </button>
            ) : null}
          </div>
        </div>
        <div className="mt-2 text-[10px] text-zinc-600">
          {evaluation.aggregate.rating_count} rating{evaluation.aggregate.rating_count === 1 ? '' : 's'}
          {' · '}{evaluation.aggregate.blind_rating_count} submitted blind
          {evaluation.aggregate.tie_count ? ` · ${evaluation.aggregate.tie_count} tie` : ''}
          {evaluation.revealed_by ? ` · revealed by ${evaluation.revealed_by}` : ''}
          {!evaluation.revealed_at && !evaluation.my_rating ? ' · save your blind rating before reveal' : ''}
        </div>
        <div className={`mt-3 rounded border px-3 py-2 text-[10px] leading-relaxed ${
          evaluation.provider_evidence.complete_for_voice_quality_scope
            ? 'border-emerald-400/25 bg-emerald-400/10 text-emerald-200'
            : 'border-amber-400/25 bg-amber-400/10 text-amber-100'
        }`}>
          <div>
            Voice-quality evidence: {evaluation.provider_evidence.complete_for_voice_quality_scope
              ? 'complete for this evaluated cohort'
              : `missing ${evaluation.provider_evidence.missing.join(', ') || 'required evidence'}`}
          </div>
          <div className="mt-1 text-zinc-500">
            Provider promotion still requires {evaluation.provider_evidence.external_provider_promotion_gates.join(', ')}.
          </div>
          {evaluation.revealed_at ? (
            <a
              className="mt-2 inline-block text-violet-300 underline underline-offset-2"
              href={`${API_BASE}/voice-model-evaluations/${evaluation.id}/evidence`}
              download={`voice-model-evaluation-${evaluation.id}.json`}
            >
              Export provider evidence JSON
            </a>
          ) : null}
        </div>
        {rate.isError ? <div className="mt-2"><ErrorNote error={rate.error} /></div> : null}
        {reveal.isError ? <div className="mt-2"><ErrorNote error={reveal.error} /></div> : null}
      </div>
    </article>
  )
}

export function VoiceModelEvaluationPanel() {
  const queryClient = useQueryClient()
  const fileRef = useRef<HTMLInputElement>(null)
  const [name, setName] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [selectedProfiles, setSelectedProfiles] = useState<string[]>([])
  const [projectId, setProjectId] = useState('')
  const [isolateVocals, setIsolateVocals] = useState(false)
  const [pitchShiftSemitones, setPitchShiftSemitones] = useState(0)
  const [referenceText, setReferenceText] = useState('')
  const [language, setLanguage] = useState('')
  const [recordingCondition, setRecordingCondition] = useState('')
  const [evaluationCohort, setEvaluationCohort] = useState('')

  const profiles = useQuery({
    queryKey: ['voice-profiles'],
    queryFn: () => api.get<VoiceProfileOut[]>('/voice-profiles'),
  })
  const projects = useQuery({
    queryKey: ['projects'],
    queryFn: () => api.get<ProjectOut[]>('/projects'),
  })
  const evaluations = useQuery({
    queryKey: ['voice-model-evaluations'],
    queryFn: () => api.get<VoiceModelEvaluationOut[]>('/voice-model-evaluations'),
    refetchInterval: (query) =>
      query.state.data?.some((evaluation) => evaluation.status === 'running')
        ? 2_000
        : 15_000,
  })
  const readyProfiles = useMemo(
    () => (profiles.data ?? []).filter((profile) =>
      profile.status === 'ready'
      && ['rvc-native', 'rvc-applio'].includes(profile.engine_id ?? ''),
    ),
    [profiles.data],
  )
  const create = useMutation({
    mutationFn: () => {
      if (!file) throw new Error('Choose one shared carrier recording')
      const body = new FormData()
      body.append('file', file)
      body.append('name', name.trim())
      body.append('profile_ids', JSON.stringify(selectedProfiles))
      body.append('isolate_vocals', String(isolateVocals))
      body.append('pitch_shift_semitones', String(pitchShiftSemitones))
      body.append('reference_text', referenceText.trim())
      body.append('language', language.trim())
      body.append('recording_condition', recordingCondition.trim())
      body.append('evaluation_cohort', evaluationCohort.trim())
      if (projectId) body.append('project_id', projectId)
      return api.postForm<VoiceModelEvaluationOut>('/voice-model-evaluations', body)
    },
    onSuccess: () => {
      showToast('info', 'Blind voice-model comparison queued')
      setName('')
      setFile(null)
      setSelectedProfiles([])
      setReferenceText('')
      if (fileRef.current) fileRef.current.value = ''
      void queryClient.invalidateQueries({ queryKey: ['voice-model-evaluations'] })
      void queryClient.invalidateQueries({ queryKey: ['voice-lab-renders'] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
  })
  const canCreate = Boolean(
    name.trim()
    && file
    && selectedProfiles.length >= 2
    && selectedProfiles.length <= 4,
  )

  return (
    <section className="mb-10">
      <SectionTitle>Blind model comparisons</SectionTitle>
      <div className="card mb-4 p-4">
        <p className="mb-4 text-xs leading-relaxed text-zinc-500">
          Run one exact carrier through 2–4 models. Candidate order is randomized and
          identities stay hidden until an audited reveal. Technical output metrics are
          not perceptual scores.
        </p>
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault()
            if (canCreate && !create.isPending) create.mutate()
          }}
        >
          <div className="grid gap-3 sm:grid-cols-2">
            <label>
              <span className="label">Evaluation name</span>
              <input
                className="input mt-1"
                maxLength={200}
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="Narration model comparison"
              />
            </label>
            <label>
              <span className="label">Shared carrier</span>
              <input
                ref={fileRef}
                className="input mt-1"
                type="file"
                accept="audio/*,video/*,.wav,.mp3,.flac,.m4a,.ogg,.mp4,.mkv"
                onChange={(event) => setFile(event.target.files?.[0] ?? null)}
              />
            </label>
          </div>
          <fieldset>
            <legend className="label">Models (choose 2–4)</legend>
            <div className="mt-1 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {readyProfiles.map((profile) => (
                <label key={profile.id} className="flex items-center gap-2 rounded border border-edge bg-ink/35 px-3 py-2 text-xs text-zinc-300">
                  <input
                    type="checkbox"
                    checked={selectedProfiles.includes(profile.id)}
                    disabled={!selectedProfiles.includes(profile.id) && selectedProfiles.length >= 4}
                    onChange={(event) => setSelectedProfiles((current) =>
                      event.target.checked
                        ? [...current, profile.id]
                        : current.filter((id) => id !== profile.id),
                    )}
                  />
                  <span className="min-w-0">
                    <span className="block truncate">{profile.name}</span>
                    {!profile.has_reference_audio ? (
                      <span className="block text-[10px] text-amber-300">
                        Target reference missing; similarity will be unavailable
                      </span>
                    ) : null}
                  </span>
                </label>
              ))}
            </div>
            {!readyProfiles.length ? (
              <p className="mt-2 text-xs text-amber-300">At least two ready RVC profiles are required.</p>
            ) : null}
          </fieldset>
          <div className="grid gap-3 sm:grid-cols-[1fr_10rem_auto]">
            <label>
              <span className="label">Project scope</span>
              <select className="input mt-1" value={projectId} onChange={(event) => setProjectId(event.target.value)}>
                <option value="">Workspace evaluation</option>
                {(projects.data ?? []).map((project) => (
                  <option key={project.id} value={project.id}>{project.name}</option>
                ))}
              </select>
            </label>
            <label>
              <span className="label">Pitch shift</span>
              <input
                className="input mt-1"
                type="number"
                min={-24}
                max={24}
                value={pitchShiftSemitones}
                onChange={(event) => setPitchShiftSemitones(Number(event.target.value))}
              />
            </label>
            <label className="flex items-end gap-2 pb-2 text-xs text-zinc-400">
              <input type="checkbox" checked={isolateVocals} onChange={(event) => setIsolateVocals(event.target.checked)} />
              Isolate vocals
            </label>
          </div>
          <div className="grid gap-3 lg:grid-cols-2">
            <label>
              <span className="label">Reference transcript (optional)</span>
              <textarea
                className="input mt-1 min-h-24"
                maxLength={12_000}
                value={referenceText}
                onChange={(event) => setReferenceText(event.target.value)}
                placeholder="Exact words spoken in the shared carrier; enables WER."
              />
            </label>
            <div className="grid gap-3 sm:grid-cols-3">
              <label>
                <span className="label">Language</span>
                <input
                  className="input mt-1"
                  maxLength={32}
                  value={language}
                  onChange={(event) => setLanguage(event.target.value)}
                  placeholder="en"
                />
              </label>
              <label>
                <span className="label">Recording condition</span>
                <input
                  className="input mt-1"
                  maxLength={100}
                  value={recordingCondition}
                  onChange={(event) => setRecordingCondition(event.target.value)}
                  placeholder="studio"
                />
              </label>
              <label>
                <span className="label">Evaluation cohort</span>
                <input
                  className="input mt-1"
                  maxLength={100}
                  value={evaluationCohort}
                  onChange={(event) => setEvaluationCohort(event.target.value)}
                  placeholder="held-out narration"
                />
              </label>
            </div>
          </div>
          <button type="submit" className="btn btn-accent" disabled={!canCreate || create.isPending}>
            {create.isPending ? 'Queueing candidates…' : 'Start blind comparison'}
          </button>
          {create.isError ? <ErrorNote error={create.error} /> : null}
        </form>
      </div>
      {evaluations.isLoading ? <Loading /> : evaluations.isError ? (
        <ErrorNote error={evaluations.error} />
      ) : !(evaluations.data ?? []).length ? (
        <Empty>No side-by-side model evaluations yet.</Empty>
      ) : (
        <div className="space-y-4">
          {(evaluations.data ?? []).map((evaluation) => (
            <EvaluationCard key={evaluation.id} evaluation={evaluation} />
          ))}
        </div>
      )}
    </section>
  )
}
