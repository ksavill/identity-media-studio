// Scope-aware search: project routes filter results; the global route spans the
// workspace. Transcript hits deep-link into the editor at the exact moment;
// speakers, voices and projects are searchable alongside media.

import { Link, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'
import { useProjectScope } from '../lib/projectScope'
import { msToClock } from '../lib/format'
import { Empty, ErrorNote, Loading, PageHeader } from '../components/bits'

interface Hit {
  kind: 'name' | 'text' | 'speaker' | 'project_speaker' | 'voice' | 'project'
  snippet: string
  // media hits
  media_file_id?: string
  media_name?: string
  start_ms?: number | null
  // scoping / entities
  project_id?: string
  project_name?: string
  global_speaker_id?: string
  speaker_id?: string
  speaker_name?: string
  voice_profile_id?: string
  voice_name?: string
}

const KIND_BADGE: Record<Hit['kind'], { label: string; className: string }> = {
  name: { label: 'media', className: 'bg-zinc-400/15 text-zinc-300' },
  text: { label: 'transcript', className: 'bg-violet-400/15 text-violet-300' },
  speaker: { label: 'speaker', className: 'bg-emerald-400/15 text-emerald-300' },
  project_speaker: { label: 'speaker', className: 'bg-emerald-400/15 text-emerald-300' },
  voice: { label: 'voice', className: 'bg-sky-400/15 text-sky-300' },
  project: { label: 'project', className: 'bg-amber-400/15 text-amber-300' },
}

function hitTarget(hit: Hit, scopedProjectId: string | null): string {
  switch (hit.kind) {
    case 'text':
      // straight to the editor, parked at the exact moment
      return hit.start_ms != null
        ? `/media/${hit.media_file_id}?t=${(hit.start_ms / 1000).toFixed(2)}`
        : `/media/${hit.media_file_id}`
    case 'name':
      return `/media/${hit.media_file_id}`
    case 'speaker':
      return `/speakers?speaker=${hit.global_speaker_id}`
    case 'project_speaker':
      return `/projects/${hit.project_id ?? scopedProjectId}/speakers`
    case 'voice':
      return '/voices'
    case 'project':
      return `/projects/${hit.project_id}`
  }
}

function hitTitle(hit: Hit): string {
  switch (hit.kind) {
    case 'name':
    case 'text':
      return hit.media_name ?? 'media'
    case 'speaker':
    case 'project_speaker':
      return hit.speaker_name ?? 'speaker'
    case 'voice':
      return hit.voice_name ?? 'voice profile'
    case 'project':
      return hit.project_name ?? 'project'
  }
}

export function SearchPage() {
  const { projectId, project } = useProjectScope()
  const [params] = useSearchParams()
  const q = params.get('q') ?? ''

  const results = useQuery({
    queryKey: ['search', projectId, q],
    queryFn: () => api.get<Hit[]>(
      `/search?q=${encodeURIComponent(q)}${projectId ? `&project_id=${projectId}` : ''}`,
    ),
    enabled: q.trim().length >= 2,
  })

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title={projectId ? 'Project search' : 'Global search'}
        sub={projectId
          ? <>Media, transcripts and speakers inside <Link to={`/projects/${projectId}`} className="text-violet-300 hover:underline">{project?.name ?? 'this project'}</Link>.</>
          : 'Media, transcripts, speakers, voices and projects across the workspace.'}
      />
      {q ? <div className="mb-5 text-xs text-zinc-500">Results for <span className="font-medium text-zinc-300">“{q}”</span>. Refine this search in the header.</div> : null}

      {results.isLoading ? <Loading /> : null}
      {results.error != null ? <ErrorNote error={results.error} /> : null}
      {!q ? <Empty>Enter at least two characters to search {projectId ? 'this project' : 'the workspace'}.</Empty> : null}
      {q && results.data?.length === 0 ? <Empty>No matches for “{q}”.</Empty> : null}
      <div className="space-y-2">
        {(results.data ?? []).map((hit, index) => {
          const badge = KIND_BADGE[hit.kind] ?? KIND_BADGE.name
          return (
            <Link
              key={`${hit.kind}-${hit.media_file_id ?? hit.global_speaker_id ?? hit.speaker_id ?? hit.voice_profile_id ?? hit.project_id}-${hit.start_ms ?? index}`}
              to={hitTarget(hit, projectId ?? null)}
              className="card block px-4 py-3 transition-all hover:-translate-y-px hover:border-edge2 hover:shadow-md"
            >
              <div className="flex items-center gap-2 text-sm">
                <span className="font-medium text-zinc-200">{hitTitle(hit)}</span>
                {!projectId && hit.project_name && hit.kind !== 'project' ? (
                  <span className="text-[11px] text-zinc-500">{hit.project_name}</span>
                ) : null}
                <span className={`ml-auto rounded-md px-1.5 py-0.5 text-[10px] font-semibold uppercase ${badge.className}`}>
                  {badge.label}
                </span>
                {hit.start_ms != null ? (
                  <span className="font-mono text-[11px] text-zinc-500" title="Opens the editor at this moment">
                    {msToClock(hit.start_ms, true)}
                  </span>
                ) : null}
              </div>
              {hit.snippet && hit.kind !== 'name' && hit.kind !== 'project' ? (
                <div className="mt-1.5 truncate text-xs text-zinc-400">{hit.snippet}</div>
              ) : null}
            </Link>
          )
        })}
      </div>
    </div>
  )
}
