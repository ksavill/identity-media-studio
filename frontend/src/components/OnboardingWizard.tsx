// First-run onboarding wizard shown by ProjectsPage when the workspace has no
// projects. Walks through: welcome → name a project → pick outcomes → add a
// recording. Query invalidation is deferred until the wizard finishes so the
// page doesn't swap to the project grid mid-flow.

import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { ProjectOut, ProjectPipelineSettings } from '../lib/api'
import { ErrorNote } from './bits'

export function OnboardingWizard({ onDone }: { onDone: () => void }) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [step, setStep] = useState(0)
  const [name, setName] = useState('')
  const [projectId, setProjectId] = useState<string | null>(null)
  const [transcribe, setTranscribe] = useState(true)
  const [isolateVocals, setIsolateVocals] = useState(false)

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['projects'] })
    void queryClient.invalidateQueries({ queryKey: ['workspace-overview'] })
  }

  const finish = () => {
    invalidate()
    onDone()
  }

  const create = useMutation({
    mutationFn: () => api.post<ProjectOut>('/projects', {
      name: name.trim(),
      description: '',
      template_id: 'general_media',
    }),
    onSuccess: (project) => {
      setProjectId(project.id)
      setStep(2)
    },
  })

  const savePipeline = useMutation({
    mutationFn: (settings: ProjectPipelineSettings) =>
      api.put<ProjectPipelineSettings>(`/projects/${projectId}/pipeline`, settings),
    onSuccess: () => setStep(3),
  })

  const saveOutcomes = () => {
    // Full settings object based on backend schema defaults; only the two
    // wizard-controlled flags vary.
    savePipeline.mutate({
      isolate_vocals: isolateVocals,
      detect_overlaps: true,
      channel_mode: 'auto',
      transcribe,
      force_alignment: false,
      speaker_count: null,
      language: null,
    })
  }

  return (
    <div className="card mx-auto max-w-xl px-6 py-6">
      {step > 0 ? (
        <div className="mb-3 text-[11px] font-semibold tracking-[0.14em] text-zinc-500 uppercase">
          Step {step} of 3
        </div>
      ) : null}

      {step === 0 ? (
        <div>
          <h2 className="text-lg font-semibold text-zinc-100">Welcome to Studio</h2>
          <p className="mt-2 text-sm text-zinc-400">
            Studio turns recordings into transcripts, cleaned audio, and reusable voices — all on
            your own hardware.
          </p>
          <div className="mt-5 flex flex-wrap items-center gap-2">
            <button type="button" className="btn btn-accent" onClick={() => setStep(1)}>
              Transcribe a recording
            </button>
            <button type="button" className="btn" onClick={finish}>
              Explore on my own
            </button>
          </div>
        </div>
      ) : null}

      {step === 1 ? (
        <form
          onSubmit={(e) => {
            e.preventDefault()
            if (name.trim() && !create.isPending) create.mutate()
          }}
        >
          <h2 className="text-lg font-semibold text-zinc-100">Name your project</h2>
          <p className="mt-2 text-sm text-zinc-400">
            A project groups your recordings, speakers and results in one place.
          </p>
          <div className="mt-4">
            <label className="label" htmlFor="onboarding-project-name">
              Project name
            </label>
            <input
              id="onboarding-project-name"
              className="input"
              value={name}
              autoFocus
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Podcast EP12"
            />
          </div>
          {create.isError ? (
            <div className="mt-3">
              <ErrorNote error={create.error} />
            </div>
          ) : null}
          <div className="mt-4">
            <button type="submit" className="btn btn-accent" disabled={!name.trim() || create.isPending}>
              {create.isPending ? 'Creating…' : 'Continue'}
            </button>
          </div>
        </form>
      ) : null}

      {step === 2 ? (
        <form
          onSubmit={(e) => {
            e.preventDefault()
            if (!savePipeline.isPending) saveOutcomes()
          }}
        >
          <h2 className="text-lg font-semibold text-zinc-100">Choose outcomes</h2>
          <p className="mt-2 text-sm text-zinc-400">
            Pick what Studio should produce when you process a recording. You can change this later.
          </p>
          <div className="mt-4 flex flex-col gap-2">
            <label className="flex items-center gap-2 text-sm text-zinc-200">
              <input
                type="checkbox"
                checked={transcribe}
                onChange={(e) => setTranscribe(e.target.checked)}
              />
              Write the transcript
            </label>
            <label className="flex items-center gap-2 text-sm text-zinc-200">
              <input type="checkbox" checked disabled />
              Find who spoke when
              <span className="text-xs text-zinc-500">always included</span>
            </label>
            <label className="flex items-center gap-2 text-sm text-zinc-200">
              <input
                type="checkbox"
                checked={isolateVocals}
                onChange={(e) => setIsolateVocals(e.target.checked)}
              />
              Remove background music &amp; noise
            </label>
          </div>
          {savePipeline.isError ? (
            <div className="mt-3">
              <ErrorNote error={savePipeline.error} />
            </div>
          ) : null}
          <div className="mt-4">
            <button type="submit" className="btn btn-accent" disabled={savePipeline.isPending}>
              {savePipeline.isPending ? 'Saving…' : 'Continue'}
            </button>
          </div>
        </form>
      ) : null}

      {step === 3 ? (
        <div>
          <h2 className="text-lg font-semibold text-zinc-100">Add your first recording</h2>
          <p className="mt-2 text-sm text-zinc-400">
            Open your new project and drop an audio or video file anywhere on the Media page — then
            press Process on the file when it shows Ready.
          </p>
          <div className="mt-5 flex flex-wrap items-center gap-3">
            <button
              type="button"
              className="btn btn-accent"
              onClick={() => {
                invalidate()
                onDone()
                if (projectId) navigate(`/projects/${projectId}`)
              }}
            >
              Open my project
            </button>
            <button type="button" className="text-xs text-zinc-500 hover:text-zinc-300" onClick={finish}>
              Skip
            </button>
          </div>
        </div>
      ) : null}
    </div>
  )
}
