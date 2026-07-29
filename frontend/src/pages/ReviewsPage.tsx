import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { Empty, ErrorNote, Loading, PageHeader } from '../components/bits'
import { ProjectPresence } from '../components/ProjectPresence'
import { API_BASE, api } from '../lib/api'
import { useProjectScope } from '../lib/projectScope'
import { showToast } from '../lib/toast'
import { currentLocale } from '../lib/locale'

type ReviewState = 'draft' | 'needs_review' | 'reviewed' | 'rejected' | 'published'

interface ReviewThread {
  id: string
  project_id: string
  media_file_id: string | null
  sequence_id: string | null
  identity_id: string | null
  subject_type: string
  subject_id: string | null
  title: string
  description: string
  state: ReviewState
  assigned_to: string | null
  due_at: string | null
  start_ms: number | null
  end_ms: number | null
  created_by: string
  version: number
  comment_count: number
  activity_count: number
  meta: Record<string, unknown>
  created_at: string
  updated_at: string
}

interface ReviewComment {
  id: string
  author: string
  body: string
  mentions: string[]
  created_at: string
}

interface ReviewActivity {
  id: string
  actor: string
  action: string
  from_state: ReviewState | null
  to_state: ReviewState | null
  details: Record<string, unknown>
  created_at: string
}

const STATES: ReviewState[] = ['draft', 'needs_review', 'reviewed', 'rejected', 'published']
const NEXT_STATES: Record<ReviewState, ReviewState[]> = {
  draft: ['needs_review'],
  needs_review: ['draft', 'reviewed', 'rejected'],
  reviewed: ['needs_review', 'published'],
  rejected: ['draft', 'needs_review'],
  published: ['needs_review'],
}

const TRANSITION_LABELS: Record<string, string> = {
  'draft>needs_review': 'Send for review',
  'needs_review>reviewed': 'Approve',
  'needs_review>rejected': 'Reject',
  'needs_review>draft': 'Back to draft',
  'reviewed>published': 'Publish',
  'reviewed>needs_review': 'Reopen review',
  'rejected>draft': 'Back to draft',
  'rejected>needs_review': 'Send for review again',
  'published>needs_review': 'Unpublish for review',
}

function label(value: string): string {
  return value.replaceAll('_', ' ')
}

function transitionLabel(current: ReviewState, next: ReviewState): string {
  return TRANSITION_LABELS[`${current}>${next}`] ?? label(next)
}

function formatDate(value: string | null): string {
  if (!value) return 'No due date'
  return new Intl.DateTimeFormat(currentLocale(), { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value))
}

export function ReviewsPage() {
  const { projectId, project } = useProjectScope()
  const qc = useQueryClient()
  const [params, setParams] = useSearchParams()
  const [stateFilter, setStateFilter] = useState(params.get('state') ?? '')
  const [selectedId, setSelectedId] = useState<string | null>(params.get('review'))
  const [showCreate, setShowCreate] = useState(false)

  const reviews = useQuery({
    queryKey: ['reviews', projectId, stateFilter],
    queryFn: () => {
      const query = new URLSearchParams()
      if (projectId) query.set('project_id', projectId)
      if (stateFilter) query.set('state', stateFilter)
      return api.get<ReviewThread[]>(`/reviews?${query}`)
    },
  })
  const selected = reviews.data?.find((thread) => thread.id === selectedId) ?? reviews.data?.[0] ?? null

  useEffect(() => {
    if (!selected || selected.id === selectedId) return
    setSelectedId(selected.id)
    const next = new URLSearchParams(params)
    next.set('review', selected.id)
    setParams(next, { replace: true })
  }, [params, selected, selectedId, setParams])

  const select = (id: string) => {
    setSelectedId(id)
    const next = new URLSearchParams(params)
    next.set('review', id)
    setParams(next, { replace: true })
  }

  return (
    <div>
      <PageHeader
        title={projectId ? 'Production review' : 'Review inbox'}
        sub={projectId
          ? `Attributed tasks, comments, assignments, and state history for ${project?.name ?? 'this project'}.`
          : 'Assigned and workspace production review across projects.'}
        actions={projectId ? (
          <button type="button" className="btn btn-accent" onClick={() => setShowCreate((value) => !value)}>
            New review task
          </button>
        ) : undefined}
      />
      {projectId ? (
        <div className="mb-4">
          <ProjectPresence
            projectId={projectId}
            surface="review"
            contextId={selected?.id ?? null}
            state="reviewing"
          />
        </div>
      ) : null}
      {showCreate && projectId ? (
        <CreateReview
          projectId={projectId}
          onCancel={() => setShowCreate(false)}
          onCreated={(thread) => {
            setShowCreate(false)
            void qc.invalidateQueries({ queryKey: ['reviews'] })
            select(thread.id)
          }}
        />
      ) : null}
      <div className="mb-3 flex items-center gap-2">
        <label className="text-xs text-zinc-500" htmlFor="review-state-filter">State</label>
        <select
          id="review-state-filter"
          className="input max-w-48"
          value={stateFilter}
          onChange={(event) => {
            const value = event.target.value
            setStateFilter(value)
            const next = new URLSearchParams(params)
            if (value) next.set('state', value)
            else next.delete('state')
            next.delete('review')
            setParams(next)
          }}
        >
          <option value="">All states</option>
          {STATES.map((state) => <option key={state} value={state}>{label(state)}</option>)}
        </select>
      </div>
      {reviews.isLoading ? <Loading /> : null}
      {reviews.error ? <ErrorNote error={reviews.error} /> : null}
      {reviews.data?.length === 0 ? <Empty>No review tasks match this filter.</Empty> : null}
      <div className="grid gap-4 xl:grid-cols-[22rem_minmax(0,1fr)]">
        <aside className="space-y-2">
          {(reviews.data ?? []).map((thread) => (
            <button
              key={thread.id}
              type="button"
              className={`card w-full p-3 text-left ${selected?.id === thread.id ? 'border-violet-400/50 bg-violet-400/8' : ''}`}
              onClick={() => select(thread.id)}
            >
              <div className="flex items-start gap-2">
                <span className="min-w-0 flex-1 text-sm font-medium text-zinc-200">{thread.title}</span>
                <span className="rounded bg-zinc-500/15 px-1.5 py-0.5 text-[9px] uppercase text-zinc-400">{label(thread.state)}</span>
              </div>
              <div className="mt-2 flex flex-wrap gap-x-3 text-[11px] text-zinc-500">
                <span>{thread.assigned_to ?? 'Unassigned'}</span>
                <span>{thread.comment_count} comments</span>
                <span>{formatDate(thread.due_at)}</span>
              </div>
            </button>
          ))}
        </aside>
        {selected ? (
          <ReviewDetail key={selected.id} thread={selected} />
        ) : (
          <section className="card p-4 text-sm text-zinc-500">
            Select a task to see its details, comments and history.
          </section>
        )}
      </div>
    </div>
  )
}

function CreateReview({
  projectId,
  onCreated,
  onCancel,
}: {
  projectId: string
  onCreated(thread: ReviewThread): void
  onCancel(): void
}) {
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [assignedTo, setAssignedTo] = useState('')
  const [dueAt, setDueAt] = useState('')
  const create = useMutation({
    mutationFn: () => api.post<ReviewThread>('/reviews', {
      project_id: projectId,
      title: title.trim(),
      description: description.trim(),
      state: 'draft',
      assigned_to: assignedTo.trim() || null,
      due_at: dueAt ? new Date(dueAt).toISOString() : null,
    }),
    onSuccess: (thread) => {
      showToast('ok', 'Review task created')
      onCreated(thread)
    },
  })
  return (
    <form
      className="card mb-4 grid gap-3 p-4 lg:grid-cols-2"
      onSubmit={(event) => {
        event.preventDefault()
        create.mutate()
      }}
    >
      <label className="label lg:col-span-2">Title
        <input className="input mt-1" value={title} onChange={(event) => setTitle(event.target.value)} required />
      </label>
      <label className="label lg:col-span-2">Review brief
        <textarea className="input mt-1 min-h-20" value={description} onChange={(event) => setDescription(event.target.value)} />
      </label>
      <label className="label">Assign to email
        <input className="input mt-1" type="email" value={assignedTo} onChange={(event) => setAssignedTo(event.target.value)} />
        <span className="mt-1 block text-[11px] font-normal text-zinc-500">Use the teammate's exact sign-in email.</span>
      </label>
      <label className="label">Due
        <input className="input mt-1" type="datetime-local" value={dueAt} onChange={(event) => setDueAt(event.target.value)} />
      </label>
      {create.error ? <div className="lg:col-span-2"><ErrorNote error={create.error} /></div> : null}
      <div className="flex justify-end gap-2 lg:col-span-2">
        <button type="button" className="btn" onClick={onCancel}>Cancel</button>
        <button type="submit" className="btn btn-accent" disabled={!title.trim() || create.isPending}>
          {create.isPending ? 'Creating…' : 'Create task'}
        </button>
      </div>
    </form>
  )
}

function ReviewDetail({ thread }: { thread: ReviewThread }) {
  const qc = useQueryClient()
  const [assignment, setAssignment] = useState(thread.assigned_to ?? '')
  const [comment, setComment] = useState('')
  const [mentions, setMentions] = useState('')
  const comments = useQuery({
    queryKey: ['review-comments', thread.id],
    queryFn: () => api.get<ReviewComment[]>(`/reviews/${thread.id}/comments`),
  })
  const activity = useQuery({
    queryKey: ['review-activity', thread.id],
    queryFn: () => api.get<ReviewActivity[]>(`/reviews/${thread.id}/activity`),
  })
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['reviews'] })
    void qc.invalidateQueries({ queryKey: ['review-comments', thread.id] })
    void qc.invalidateQueries({ queryKey: ['review-activity', thread.id] })
  }
  const update = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      api.patch<ReviewThread>(`/reviews/${thread.id}`, {
        expected_version: thread.version,
        ...payload,
      }),
    onSuccess: () => {
      showToast('ok', 'Review updated')
      refresh()
    },
  })
  const addComment = useMutation({
    mutationFn: () => api.post<ReviewComment>(`/reviews/${thread.id}/comments`, {
      body: comment.trim(),
      mentions: mentions.split(',').map((value) => value.trim()).filter(Boolean),
    }),
    onSuccess: () => {
      setComment('')
      setMentions('')
      showToast('ok', 'Comment added')
      refresh()
    },
  })
  const mediaTarget = thread.media_file_id
    ? `/media/${thread.media_file_id}${thread.start_ms != null ? `?t=${(thread.start_ms / 1000).toFixed(2)}` : ''}`
    : null
  const replacementQa = thread.subject_type === 'face_replacement_output'
  const qaAssets = replacementQa ? [
    ['Source evidence', thread.meta.source_evidence_asset_id],
    ['Target reference', thread.meta.target_reference_asset_id],
    ['Disclosed preview', thread.meta.preview_asset_id],
    ['Output', thread.meta.output_asset_id],
  ].filter((item): item is [string, string] => typeof item[1] === 'string') : []
  const qaChecklist = Array.isArray(thread.meta.qa_checklist)
    ? thread.meta.qa_checklist.filter((item): item is string => typeof item === 'string')
    : []
  const videoReplacementQa = thread.meta.source_modality === 'video_face_track'

  return (
    <section className="space-y-4">
      <div className="card p-4">
        <div className="flex flex-wrap items-start gap-3">
          <div className="min-w-0 flex-1">
            <h2 className="text-lg font-semibold text-zinc-100">{thread.title}</h2>
            <p className="mt-1 whitespace-pre-wrap text-sm text-zinc-400">{thread.description || 'No review brief.'}</p>
          </div>
          {mediaTarget ? <Link to={mediaTarget} className="btn">Open subject</Link> : null}
        </div>
        <div className="mt-4 grid gap-3 md:grid-cols-[1fr_auto]">
          <label className="label">Assigned reviewer
            <input className="input mt-1" type="email" value={assignment} onChange={(event) => setAssignment(event.target.value)} />
            <span className="mt-1 block text-[11px] font-normal text-zinc-500">Use the teammate's exact sign-in email.</span>
          </label>
          <button
            type="button"
            className="btn self-end"
            disabled={update.isPending || assignment === (thread.assigned_to ?? '')}
            onClick={() => update.mutate(assignment.trim() ? { assigned_to: assignment.trim() } : { clear_assignment: true })}
          >
            Save assignment
          </button>
        </div>
        <div className="mt-4 flex flex-wrap gap-2">
          {NEXT_STATES[thread.state].map((state) => (
            <button
              key={state}
              type="button"
              className={state === 'reviewed' || state === 'published' ? 'btn btn-accent' : 'btn'}
              disabled={update.isPending}
              onClick={() => update.mutate({ state, note: `Moved to ${label(state)}` })}
            >
              {transitionLabel(thread.state, state)}
            </button>
          ))}
        </div>
        <div className="mt-3 text-[11px] text-zinc-500">
          Version {thread.version} · created by {thread.created_by} · {formatDate(thread.due_at)}
        </div>
        {update.error ? <div className="mt-3"><ErrorNote error={update.error} /></div> : null}
      </div>

      {replacementQa ? (
        <div className="card p-4">
          <h3 className="text-sm font-semibold text-zinc-200">Synthetic likeness comparison</h3>
          <p className="mt-1 text-xs text-amber-200/70">
            Review the source evidence and generated result side by side. The preview carries Studio-native visible disclosure.
          </p>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            {qaAssets.map(([labelText, assetId]) => (
              <div className="overflow-hidden rounded border border-edge bg-black" key={assetId}>
                {videoReplacementQa && (labelText === 'Disclosed preview' || labelText === 'Output') ? (
                  <video className="aspect-video w-full object-contain" controls preload="metadata" src={`${API_BASE}/assets/${assetId}/download?inline=true`} />
                ) : (
                  <img className="aspect-[4/3] w-full object-contain" src={`${API_BASE}/assets/${assetId}/download?inline=true`} alt={labelText} />
                )}
                <div className="border-t border-edge bg-panel2 px-3 py-2 text-[11px] font-medium text-zinc-400">{labelText}</div>
              </div>
            ))}
          </div>
          {qaChecklist.length ? (
            <div className="mt-3">
              <div className="label">Required QA evidence</div>
              <div className="flex flex-wrap gap-2">
                {qaChecklist.map((item) => <span className="rounded border border-edge bg-panel2 px-2 py-1 text-[10px] text-zinc-400" key={item}>{label(item)}</span>)}
              </div>
            </div>
          ) : null}
          {typeof thread.meta.disclosure === 'string' ? (
            <div className="mt-3 rounded border border-amber-400/20 bg-amber-400/5 p-3 text-xs text-amber-100/80">
              {thread.meta.disclosure}
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="card p-4">
        <h3 className="text-sm font-semibold text-zinc-200">Comments and mentions</h3>
        {comments.isLoading ? <Loading /> : null}
        <div className="mt-3 space-y-2">
          {(comments.data ?? []).map((item) => (
            <div key={item.id} className="rounded border border-edge bg-ink/30 p-3">
              <div className="text-[11px] text-zinc-500">{item.author} · {formatDate(item.created_at)}</div>
              <div className="mt-1 whitespace-pre-wrap text-sm text-zinc-300">{item.body}</div>
              {item.mentions.length ? <div className="mt-1 text-[10px] text-violet-300">Mentioned: {item.mentions.join(', ')}</div> : null}
            </div>
          ))}
        </div>
        <textarea className="input mt-3 min-h-20" placeholder="Add review evidence or feedback…" value={comment} onChange={(event) => setComment(event.target.value)} />
        <input className="input mt-2" placeholder="Mention emails, comma separated" value={mentions} onChange={(event) => setMentions(event.target.value)} />
        <p className="mt-1 text-[11px] text-zinc-500">Use the teammate's exact sign-in email.</p>
        <button type="button" className="btn btn-accent mt-2" disabled={!comment.trim() || addComment.isPending} onClick={() => addComment.mutate()}>
          {addComment.isPending ? 'Posting…' : 'Post comment'}
        </button>
        {addComment.error ? <div className="mt-2"><ErrorNote error={addComment.error} /></div> : null}
      </div>

      <div className="card p-4">
        <h3 className="text-sm font-semibold text-zinc-200">Attributed activity</h3>
        <div className="mt-3 space-y-2">
          {(activity.data ?? []).map((item) => (
            <div key={item.id} className="flex flex-wrap gap-x-2 text-xs text-zinc-400">
              <span className="font-medium text-zinc-300">{item.actor}</span>
              <span>{label(item.action)}</span>
              {item.from_state && item.to_state ? <span>{label(item.from_state)} → {label(item.to_state)}</span> : null}
              <span className="ml-auto text-zinc-600">{formatDate(item.created_at)}</span>
            </div>
          ))}
        </div>
      </div>
    </section>
  )
}
