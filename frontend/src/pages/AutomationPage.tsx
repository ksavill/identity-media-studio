import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { api } from '../lib/api'
import type {
  MediaOut,
  WorkflowAction,
  WorkflowRecipeOut,
  WorkflowRunOut,
  WorkflowScheduleOut,
  WorkflowStepDefinition,
} from '../lib/api'
import { ErrorNote, Loading, PageHeader, SectionTitle } from '../components/bits'
import { ConfirmDialog } from '../components/Dialog'
import { currentLocale } from '../lib/locale'

const MEDIA_PRESETS = [
  ['isolate', 'Isolate vocals'],
  ['diarize', 'Diarize speakers'],
  ['transcribe', 'Transcribe'],
  ['diarize_transcribe', 'Diarize and transcribe'],
  ['denoise_audio', 'Denoise audio'],
  ['dereverb_audio', 'Reduce reverberation'],
  ['declip_audio', 'Repair clipping'],
  ['remove_audio_hum', 'Remove mains hum'],
  ['cleanup_dialogue', 'Clean up dialogue'],
  ['restore_audio', 'Full audio restoration'],
  ['normalize_podcast', 'Podcast loudness'],
  ['normalize_streaming', 'Streaming loudness'],
  ['normalize_broadcast', 'Broadcast loudness'],
  ['normalize_dialogue', 'Dialogue loudness'],
  ['analyze_audio_events', 'Detect audio events'],
  ['analyze_transcript_safety', 'Screen transcript safety'],
  ['translate_transcript', 'Translate transcript'],
  ['export_speakers', 'Export speaker package'],
  ['analyze_faces', 'Analyze photo faces'],
  ['analyze_video_faces', 'Analyze video faces'],
] as const

const PROJECT_PRESETS = [['match_speakers', 'Match speakers across project']] as const

function newStep(index: number): WorkflowStepDefinition {
  return {
    key: `step_${index + 1}`,
    name: index === 0 ? 'Match speakers' : `Step ${index + 1}`,
    action: 'process_project',
    preset: 'match_speakers',
    params: {},
    continue_on_error: false,
  }
}

function requiresMedia(recipe: WorkflowRecipeOut | undefined): boolean {
  return Boolean(recipe?.steps.some((step) => step.action === 'process_media'))
}

function statusClass(status: string): string {
  if (status === 'succeeded') return 'text-emerald-300'
  if (status === 'failed' || status === 'canceled') return 'text-red-300'
  if (status === 'completed_with_errors') return 'text-amber-300'
  return 'text-violet-300'
}

const TIMEZONE_OPTIONS: readonly string[] =
  typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : []

type ScheduleFrequency = 'daily' | 'weekly' | 'hourly' | 'custom'

const WEEKDAYS = [
  ['1', 'Monday'],
  ['2', 'Tuesday'],
  ['3', 'Wednesday'],
  ['4', 'Thursday'],
  ['5', 'Friday'],
  ['6', 'Saturday'],
  ['0', 'Sunday'],
] as const

function buildCron(frequency: ScheduleFrequency, time: string, weekday: string): string {
  if (frequency === 'hourly') return '0 * * * *'
  const [hour, minute] = time.split(':')
  if (!hour || !minute) return ''
  const prefix = `${Number(minute)} ${Number(hour)}`
  return frequency === 'weekly' ? `${prefix} * * ${weekday}` : `${prefix} * * *`
}

export function AutomationPage() {
  const { id: projectId = '' } = useParams()
  const queryClient = useQueryClient()
  const [recipeName, setRecipeName] = useState('')
  const [recipeDescription, setRecipeDescription] = useState('')
  const [steps, setSteps] = useState<WorkflowStepDefinition[]>([newStep(0)])
  const [runTargets, setRunTargets] = useState<Record<string, string>>({})
  const [scheduleRecipeId, setScheduleRecipeId] = useState('')
  const [scheduleName, setScheduleName] = useState('')
  const [scheduleFrequency, setScheduleFrequency] = useState<ScheduleFrequency>('daily')
  const [scheduleTime, setScheduleTime] = useState('02:00')
  const [scheduleWeekday, setScheduleWeekday] = useState('1')
  const [cronExpression, setCronExpression] = useState('0 2 * * *')
  const [scheduleTimezone, setScheduleTimezone] = useState(
    Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
  )
  const [scheduleMediaId, setScheduleMediaId] = useState('')
  const [deactivateTarget, setDeactivateTarget] = useState<WorkflowRecipeOut | null>(null)

  const recipes = useQuery({
    queryKey: ['workflow-recipes', projectId],
    queryFn: () => api.get<WorkflowRecipeOut[]>(
      `/automation/recipes?project_id=${encodeURIComponent(projectId)}`,
    ),
  })
  const schedules = useQuery({
    queryKey: ['workflow-schedules', projectId],
    queryFn: () => api.get<WorkflowScheduleOut[]>('/automation/schedules'),
  })
  const runs = useQuery({
    queryKey: ['workflow-runs', projectId],
    queryFn: () => api.get<WorkflowRunOut[]>('/automation/runs?limit=100'),
    refetchInterval: 3_000,
  })
  const media = useQuery({
    queryKey: ['project-media', projectId],
    queryFn: () => api.get<MediaOut[]>(`/projects/${projectId}/media`),
  })

  const projectRecipes = useMemo(() => recipes.data ?? [], [recipes.data])
  const recipeIds = useMemo(
    () => new Set(projectRecipes.map((recipe) => recipe.id)),
    [projectRecipes],
  )
  const projectSchedules = (schedules.data ?? []).filter((row) => recipeIds.has(row.recipe_id))
  const projectRuns = (runs.data ?? []).filter((row) => row.project_id === projectId)
  const scheduledRecipe = projectRecipes.find((row) => row.id === scheduleRecipeId)
  const effectiveCron = scheduleFrequency === 'custom'
    ? cronExpression.trim()
    : buildCron(scheduleFrequency, scheduleTime, scheduleWeekday)

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['workflow-recipes', projectId] })
    void queryClient.invalidateQueries({ queryKey: ['workflow-schedules', projectId] })
    void queryClient.invalidateQueries({ queryKey: ['workflow-runs', projectId] })
  }

  const createRecipe = useMutation({
    mutationFn: () => api.post<WorkflowRecipeOut>('/automation/recipes', {
      project_id: projectId,
      name: recipeName.trim(),
      description: recipeDescription.trim(),
      steps,
    }),
    onSuccess: (recipe) => {
      setRecipeName('')
      setRecipeDescription('')
      setSteps([newStep(0)])
      setScheduleRecipeId(recipe.id)
      invalidate()
    },
  })
  const updateRecipe = useMutation({
    mutationFn: ({ id, is_active }: { id: string; is_active: boolean }) => (
      api.patch<WorkflowRecipeOut>(`/automation/recipes/${id}`, { is_active })
    ),
    onSuccess: invalidate,
  })
  const runRecipe = useMutation({
    mutationFn: (recipe: WorkflowRecipeOut) => api.post<WorkflowRunOut>(
      `/automation/recipes/${recipe.id}/runs`,
      { target_media_id: runTargets[recipe.id] || null },
    ),
    onSuccess: invalidate,
  })
  const createSchedule = useMutation({
    mutationFn: () => api.post<WorkflowScheduleOut>('/automation/schedules', {
      recipe_id: scheduleRecipeId,
      name: scheduleName.trim(),
      cron_expression: effectiveCron,
      timezone: scheduleTimezone.trim(),
      target_media_id: scheduleMediaId || null,
      is_active: true,
    }),
    onSuccess: () => {
      setScheduleName('')
      setScheduleMediaId('')
      invalidate()
    },
  })
  const updateSchedule = useMutation({
    mutationFn: ({ id, is_active }: { id: string; is_active: boolean }) => (
      api.patch<WorkflowScheduleOut>(`/automation/schedules/${id}`, { is_active })
    ),
    onSuccess: invalidate,
  })
  const runSchedule = useMutation({
    mutationFn: (id: string) => api.post<WorkflowRunOut>(
      `/automation/schedules/${id}/run`,
      {},
    ),
    onSuccess: invalidate,
  })
  const cancelRun = useMutation({
    mutationFn: (id: string) => api.post<WorkflowRunOut>(
      `/automation/runs/${id}/cancel`,
      {},
    ),
    onSuccess: invalidate,
  })
  const retryRun = useMutation({
    mutationFn: (id: string) => api.post<WorkflowRunOut>(
      `/automation/runs/${id}/retry`,
      {},
    ),
    onSuccess: invalidate,
  })

  const setStep = (index: number, patch: Partial<WorkflowStepDefinition>) => {
    setSteps((current) => current.map((step, stepIndex) => (
      stepIndex === index ? { ...step, ...patch } : step
    )))
  }

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader
        title="Workflow automation"
        sub="Turn Studio operations into reusable, versioned recipes and timezone-aware schedules."
      />

      <section className="mb-8">
        <SectionTitle>Create recipe</SectionTitle>
        <div className="card space-y-4 p-4">
          <div className="grid gap-3 md:grid-cols-2">
            <input
              className="input"
              aria-label="Recipe name"
              maxLength={160}
              placeholder="Recipe name"
              value={recipeName}
              onChange={(event) => setRecipeName(event.target.value)}
            />
            <input
              className="input"
              aria-label="Recipe description"
              maxLength={4000}
              placeholder="What this workflow accomplishes"
              value={recipeDescription}
              onChange={(event) => setRecipeDescription(event.target.value)}
            />
          </div>
          <div className="space-y-2">
            {steps.map((step, index) => {
              const options = step.action === 'process_media' ? MEDIA_PRESETS : PROJECT_PRESETS
              return (
                <div className="grid gap-2 rounded-lg border border-edge bg-ink/35 p-3 lg:grid-cols-[150px_minmax(0,1fr)_230px_auto_auto]" key={`${step.key}-${index}`}>
                  <select
                    className="input"
                    aria-label={`Action for step ${index + 1}`}
                    value={step.action}
                    onChange={(event) => {
                      const action = event.target.value as WorkflowAction
                      setStep(index, {
                        action,
                        preset: action === 'process_media' ? 'diarize' : 'match_speakers',
                      })
                    }}
                  >
                    <option value="process_project">Project</option>
                    <option value="process_media">Media</option>
                  </select>
                  <input
                    className="input"
                    aria-label={`Name for step ${index + 1}`}
                    maxLength={160}
                    value={step.name}
                    onChange={(event) => setStep(index, { name: event.target.value })}
                  />
                  <select
                    className="input"
                    aria-label={`Preset for step ${index + 1}`}
                    value={step.preset}
                    onChange={(event) => setStep(index, { preset: event.target.value as WorkflowStepDefinition['preset'] })}
                  >
                    {options.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                  </select>
                  <label className="flex items-center gap-2 px-2 text-xs text-zinc-400">
                    <input
                      checked={step.continue_on_error}
                      type="checkbox"
                      onChange={(event) => setStep(index, { continue_on_error: event.target.checked })}
                    />
                    Continue on error
                  </label>
                  <button
                    className="btn btn-danger"
                    disabled={steps.length === 1}
                    type="button"
                    onClick={() => setSteps((current) => current.filter((_, stepIndex) => stepIndex !== index))}
                  >
                    Remove
                  </button>
                </div>
              )
            })}
          </div>
          <div className="flex flex-wrap justify-between gap-2">
            <button
              className="btn"
              disabled={steps.length >= 20}
              type="button"
              onClick={() => setSteps((current) => [...current, newStep(current.length)])}
            >
              Add step
            </button>
            <button
              className="btn btn-accent"
              disabled={!recipeName.trim() || steps.some((step) => !step.name.trim()) || createRecipe.isPending}
              type="button"
              onClick={() => createRecipe.mutate()}
            >
              {createRecipe.isPending ? 'Creating…' : 'Create versioned recipe'}
            </button>
          </div>
          {createRecipe.isError ? <ErrorNote error={createRecipe.error} /> : null}
        </div>
      </section>

      <section className="mb-8">
        <SectionTitle>Recipes</SectionTitle>
        {recipes.isLoading ? <Loading /> : recipes.isError ? <ErrorNote error={recipes.error} /> : projectRecipes.length === 0 ? (
          <div className="card p-4 text-sm text-zinc-500">No workflow recipes yet.</div>
        ) : (
          <div className="space-y-3">
            {projectRecipes.map((recipe) => (
              <div className="card p-4" key={recipe.id}>
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="text-sm font-semibold text-zinc-200">
                      {recipe.name} <span className="text-xs font-normal text-violet-300">v{recipe.version}</span>
                    </div>
                    <p className="mt-1 text-xs text-zinc-500">{recipe.description || 'No description'}</p>
                    <div className="mt-2 text-[11px] text-zinc-500">
                      {recipe.steps.map((step) => step.name).join(' → ')}
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {requiresMedia(recipe) ? (
                      <select
                        className="input min-w-52"
                        aria-label={`Target media for ${recipe.name}`}
                        value={runTargets[recipe.id] ?? ''}
                        onChange={(event) => setRunTargets((current) => ({ ...current, [recipe.id]: event.target.value }))}
                      >
                        <option value="">Select target media</option>
                        {(media.data ?? []).filter((row) => row.status === 'ready').map((row) => (
                          <option key={row.id} value={row.id}>{row.display_name}</option>
                        ))}
                      </select>
                    ) : null}
                    <button
                      className="btn btn-accent"
                      disabled={!recipe.is_active || (requiresMedia(recipe) && !runTargets[recipe.id]) || runRecipe.isPending}
                      type="button"
                      onClick={() => runRecipe.mutate(recipe)}
                    >
                      Run now
                    </button>
                    <button
                      className={recipe.is_active ? 'btn btn-danger' : 'btn'}
                      disabled={updateRecipe.isPending}
                      type="button"
                      onClick={() => {
                        if (recipe.is_active) setDeactivateTarget(recipe)
                        else updateRecipe.mutate({ id: recipe.id, is_active: true })
                      }}
                    >
                      {recipe.is_active ? 'Deactivate' : 'Activate'}
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
        {runRecipe.isError ? <div className="mt-3"><ErrorNote error={runRecipe.error} /></div> : null}
      </section>

      <section className="mb-8">
        <SectionTitle>Schedules</SectionTitle>
        <p className="mb-3 text-xs text-zinc-500">
          Schedules run the recipe automatically — leave this empty if you only run recipes by hand.
        </p>
        <div className="card p-4">
          <div className="grid gap-2 lg:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_220px_minmax(0,1fr)_auto]">
            <select className="input" aria-label="Scheduled recipe" value={scheduleRecipeId} onChange={(event) => {
              setScheduleRecipeId(event.target.value)
              setScheduleMediaId('')
            }}>
              <option value="">Select recipe</option>
              {projectRecipes.filter((row) => row.is_active).map((recipe) => (
                <option key={recipe.id} value={recipe.id}>{recipe.name}</option>
              ))}
            </select>
            <input className="input" aria-label="Schedule name" maxLength={160} placeholder="Schedule name" value={scheduleName} onChange={(event) => setScheduleName(event.target.value)} />
            <input
              className="input"
              aria-label="Schedule IANA timezone"
              list={TIMEZONE_OPTIONS.length ? 'schedule-timezone-options' : undefined}
              maxLength={100}
              placeholder="IANA timezone"
              value={scheduleTimezone}
              onChange={(event) => setScheduleTimezone(event.target.value)}
            />
            {requiresMedia(scheduledRecipe) ? (
              <select className="input" aria-label="Scheduled target media" value={scheduleMediaId} onChange={(event) => setScheduleMediaId(event.target.value)}>
                <option value="">Select target media</option>
                {(media.data ?? []).filter((row) => row.status === 'ready').map((row) => (
                  <option key={row.id} value={row.id}>{row.display_name}</option>
                ))}
              </select>
            ) : <div />}
            <button
              className="btn btn-accent"
              disabled={!scheduleRecipeId || !scheduleName.trim() || !effectiveCron || !scheduleTimezone.trim() || (requiresMedia(scheduledRecipe) && !scheduleMediaId) || createSchedule.isPending}
              type="button"
              onClick={() => createSchedule.mutate()}
            >
              Add schedule
            </button>
          </div>
          {TIMEZONE_OPTIONS.length ? (
            <datalist id="schedule-timezone-options">
              {TIMEZONE_OPTIONS.map((zone) => <option key={zone} value={zone} />)}
            </datalist>
          ) : null}
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <select
              className="input max-w-44"
              aria-label="Schedule frequency"
              value={scheduleFrequency}
              onChange={(event) => setScheduleFrequency(event.target.value as ScheduleFrequency)}
            >
              <option value="daily">Every day at…</option>
              <option value="weekly">Every week on…</option>
              <option value="hourly">Every hour</option>
              <option value="custom">Custom (cron)</option>
            </select>
            {scheduleFrequency === 'weekly' ? (
              <select
                className="input max-w-40"
                aria-label="Schedule day of week"
                value={scheduleWeekday}
                onChange={(event) => setScheduleWeekday(event.target.value)}
              >
                {WEEKDAYS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            ) : null}
            {scheduleFrequency === 'daily' || scheduleFrequency === 'weekly' ? (
              <input
                className="input max-w-32"
                aria-label="Schedule time of day"
                type="time"
                value={scheduleTime}
                onChange={(event) => setScheduleTime(event.target.value)}
              />
            ) : null}
            {scheduleFrequency === 'custom' ? (
              <div className="min-w-56 max-w-72 flex-1">
                <input className="input font-mono" aria-label="Five-field cron expression" maxLength={120} title="minute hour day month weekday" value={cronExpression} onChange={(event) => setCronExpression(event.target.value)} />
              </div>
            ) : (
              <code className="rounded border border-edge bg-ink/35 px-2 py-1 text-[11px] text-zinc-400">
                cron: {effectiveCron || '—'}
              </code>
            )}
          </div>
          <p className="mt-2 text-[11px] text-zinc-500">
            Five-field cron: minute, hour, day of month, month, day of week. Times are evaluated in the selected IANA timezone, including daylight-saving transitions.
          </p>
          {createSchedule.isError ? <div className="mt-3"><ErrorNote error={createSchedule.error} /></div> : null}
        </div>
        <div className="mt-3 space-y-2">
          {schedules.isLoading ? <Loading /> : schedules.isError ? <ErrorNote error={schedules.error} /> : projectSchedules.length === 0 ? (
            <div className="card p-4 text-sm text-zinc-500">No schedules configured.</div>
          ) : projectSchedules.map((schedule) => (
            <div className="card flex flex-wrap items-center justify-between gap-3 px-4 py-3" key={schedule.id}>
              <div>
                <div className="text-sm font-medium text-zinc-200">{schedule.name}</div>
                <div className="mt-1 text-xs text-zinc-500">
                  <code>{schedule.cron_expression}</code> · {schedule.timezone} · {schedule.next_run_at ? `next ${new Date(schedule.next_run_at).toLocaleString(currentLocale())}` : 'paused'}
                </div>
                {schedule.last_status ? (
                  <div className={`mt-1 text-[11px] ${statusClass(schedule.last_status)}`}>
                    Last {schedule.last_status}{schedule.consecutive_failures ? ` · ${schedule.consecutive_failures} consecutive issue(s)` : ''}
                  </div>
                ) : null}
              </div>
              <div className="flex gap-2">
                <button className="btn" disabled={!schedule.is_active || runSchedule.isPending} type="button" onClick={() => runSchedule.mutate(schedule.id)}>Run now</button>
                <button
                  className={schedule.is_active ? 'btn btn-danger' : 'btn'}
                  disabled={updateSchedule.isPending}
                  type="button"
                  onClick={() => updateSchedule.mutate({ id: schedule.id, is_active: !schedule.is_active })}
                >
                  {schedule.is_active ? 'Pause' : 'Resume'}
                </button>
              </div>
            </div>
          ))}
        </div>
      </section>

      <section className="mb-10">
        <SectionTitle>Run history</SectionTitle>
        {runs.isLoading ? <Loading /> : runs.isError ? <ErrorNote error={runs.error} /> : projectRuns.length === 0 ? (
          <div className="card p-4 text-sm text-zinc-500">No workflow runs yet.</div>
        ) : (
          <div className="space-y-2">
            {projectRuns.map((run) => (
              <div className="card p-4" key={run.id}>
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="text-sm text-zinc-200">
                      {String((run.recipe_snapshot as { name?: string }).name ?? run.recipe_id ?? 'Retired recipe')}
                      {' '}<span className={statusClass(run.status)}>{run.status.replaceAll('_', ' ')}</span>
                    </div>
                    <div className="mt-1 text-[11px] text-zinc-500">
                      {run.trigger} · {new Date(run.created_at).toLocaleString(currentLocale())} · {run.created_by}
                    </div>
                    <div className="mt-2 flex flex-wrap gap-2">
                      {run.steps.map((step) => (
                        <span className={`rounded border border-edge px-2 py-1 text-[11px] ${statusClass(step.status)}`} key={step.id}>
                          {step.step_order + 1}. {step.name}: {step.status}
                        </span>
                      ))}
                    </div>
                    {run.error ? <div className="mt-2 text-xs text-red-300">{run.error}</div> : null}
                  </div>
                  <div className="flex gap-2">
                    {run.status === 'queued' || run.status === 'running' ? (
                      <button className="btn btn-danger" disabled={cancelRun.isPending} type="button" onClick={() => cancelRun.mutate(run.id)}>Cancel</button>
                    ) : (
                      <button className="btn" disabled={retryRun.isPending} type="button" onClick={() => retryRun.mutate(run.id)}>Retry snapshot</button>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
        {cancelRun.isError ? <div className="mt-3"><ErrorNote error={cancelRun.error} /></div> : null}
        {retryRun.isError ? <div className="mt-3"><ErrorNote error={retryRun.error} /></div> : null}
      </section>

      <ConfirmDialog
        busy={updateRecipe.isPending}
        confirmLabel="Deactivate"
        description={
          deactivateTarget
            ? `Schedules using ${deactivateTarget.name} will stop running, and it cannot be run manually until it is reactivated.`
            : undefined
        }
        open={deactivateTarget !== null}
        title="Deactivate this recipe?"
        tone="danger"
        onCancel={() => setDeactivateTarget(null)}
        onConfirm={() => {
          if (deactivateTarget) {
            updateRecipe.mutate(
              { id: deactivateTarget.id, is_active: false },
              { onSuccess: () => setDeactivateTarget(null) },
            )
          }
        }}
      />
    </div>
  )
}
