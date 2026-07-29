export type JsonObject = Record<string, unknown>

export interface Project {
  id: string
  name: string
  description: string
  settings: JsonObject
  created_at: string
}

export interface Media {
  id: string
  project_id: string
  display_name: string
  kind: 'unknown' | 'audio' | 'image' | 'video' | 'compound'
  status: 'uploaded' | 'ingesting' | 'ready' | 'error'
  duration_ms: number | null
  [key: string]: unknown
}

export interface Job {
  id: string
  type: string
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'canceled'
  progress: number
  error: string | null
  [key: string]: unknown
}

export interface WorkflowStep {
  key: string
  name: string
  action: 'process_media' | 'process_project'
  preset: string
  params?: JsonObject
  continue_on_error?: boolean
}

export interface WorkflowRecipe {
  id: string
  project_id: string
  name: string
  description: string
  version: number
  steps: WorkflowStep[]
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface WorkflowRun {
  id: string
  recipe_id: string | null
  project_id: string
  media_file_id: string | null
  trigger: 'manual' | 'scheduled' | 'retry'
  status:
    | 'queued'
    | 'running'
    | 'succeeded'
    | 'completed_with_errors'
    | 'failed'
    | 'canceled'
  recipe_snapshot: JsonObject
  steps: JsonObject[]
  error: string
  created_at: string
  updated_at: string
}

export interface StudioClientOptions {
  baseUrl: string
  token: string
  fetch?: typeof globalThis.fetch
  timeoutMs?: number
}

export interface RequestOptions {
  query?: Record<string, string | number | boolean | null | undefined>
  body?: unknown
  idempotencyKey?: string
  signal?: AbortSignal
}

export class StudioAPIError extends Error {
  readonly status: number
  readonly detail: unknown
  readonly requestId: string | null

  constructor(status: number, detail: unknown, requestId: string | null) {
    super(`Studio returned ${status}: ${formatDetail(detail)}${requestId ? ` (request ${requestId})` : ''}`)
    this.name = 'StudioAPIError'
    this.status = status
    this.detail = detail
    this.requestId = requestId
  }
}

function formatDetail(detail: unknown): string {
  if (typeof detail === 'string') return detail
  try {
    return JSON.stringify(detail)
  } catch {
    return String(detail)
  }
}

function automaticIdempotencyKey(prefix: string): string {
  const random = globalThis.crypto?.randomUUID?.()
    ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`
  return `sdk-${prefix}-${random}`
}

export class IdentityMediaStudioClient {
  readonly baseUrl: string
  private readonly token: string
  private readonly fetcher: typeof globalThis.fetch
  private readonly timeoutMs: number

  constructor(options: StudioClientOptions) {
    if (!options.token) throw new TypeError('Studio API token is required')
    this.baseUrl = `${options.baseUrl.replace(/\/+$/, '')}/api/v1/`
    this.token = options.token
    this.fetcher = options.fetch ?? globalThis.fetch.bind(globalThis)
    this.timeoutMs = options.timeoutMs ?? 60_000
  }

  async request<T>(
    method: string,
    path: string,
    options: RequestOptions = {},
  ): Promise<T> {
    const url = new URL(path.replace(/^\/+/, ''), this.baseUrl)
    for (const [key, value] of Object.entries(options.query ?? {})) {
      if (value !== null && value !== undefined) url.searchParams.set(key, String(value))
    }
    const timeoutController = new AbortController()
    const timeout = setTimeout(() => timeoutController.abort(), this.timeoutMs)
    const signal = options.signal
      ? AbortSignal.any([options.signal, timeoutController.signal])
      : timeoutController.signal
    const headers: Record<string, string> = {
      Authorization: `Bearer ${this.token}`,
      Accept: 'application/json',
      'User-Agent': '@identity-media-studio/sdk/0.1.0',
    }
    if (options.body !== undefined) headers['Content-Type'] = 'application/json'
    if (options.idempotencyKey) headers['Idempotency-Key'] = options.idempotencyKey
    let response: Response
    try {
      response = await this.fetcher(url, {
        method,
        headers,
        body: options.body === undefined ? undefined : JSON.stringify(options.body),
        signal,
      })
    } finally {
      clearTimeout(timeout)
    }
    const text = await response.text()
    let payload: unknown = undefined
    if (text) {
      try {
        payload = JSON.parse(text)
      } catch {
        payload = text.slice(0, 2000)
      }
    }
    if (!response.ok) {
      const detail = typeof payload === 'object' && payload !== null && 'detail' in payload
        ? (payload as { detail: unknown }).detail
        : payload
      throw new StudioAPIError(
        response.status,
        detail,
        response.headers.get('x-request-id'),
      )
    }
    return payload as T
  }

  listProjects(): Promise<Project[]> {
    return this.request('GET', 'projects')
  }

  createProject(
    name: string,
    options: { description?: string; idempotencyKey?: string } = {},
  ): Promise<Project> {
    return this.request('POST', 'projects', {
      body: { name, description: options.description ?? '' },
      idempotencyKey: options.idempotencyKey ?? automaticIdempotencyKey('project'),
    })
  }

  listMedia(projectId: string): Promise<Media[]> {
    return this.request('GET', `projects/${projectId}/media`)
  }

  processMedia(
    mediaId: string,
    preset: string,
    options: { params?: JsonObject; idempotencyKey?: string } = {},
  ): Promise<Job> {
    return this.request('POST', `media/${mediaId}/process`, {
      body: { preset, params: options.params ?? {} },
      idempotencyKey: options.idempotencyKey ?? automaticIdempotencyKey('process'),
    })
  }

  listJobs(): Promise<Job[]> {
    return this.request('GET', 'jobs')
  }

  getJob(jobId: string): Promise<Job> {
    return this.request('GET', `jobs/${jobId}`)
  }

  async waitForJob(
    jobId: string,
    options: { timeoutMs?: number; pollIntervalMs?: number; signal?: AbortSignal } = {},
  ): Promise<Job> {
    const deadline = Date.now() + (options.timeoutMs ?? 900_000)
    while (true) {
      const job = await this.getJob(jobId)
      if (['succeeded', 'failed', 'canceled'].includes(job.status)) return job
      if (Date.now() >= deadline) {
        throw new Error(`Studio job ${jobId} did not finish before the deadline`)
      }
      await new Promise<void>((resolve, reject) => {
        const timer = setTimeout(resolve, Math.max(50, options.pollIntervalMs ?? 1_000))
        options.signal?.addEventListener('abort', () => {
          clearTimeout(timer)
          reject(options.signal?.reason)
        }, { once: true })
      })
    }
  }

  listIdentities(options: {
    query?: string
    projectId?: string
    limit?: number
  } = {}): Promise<JsonObject[]> {
    return this.request('GET', 'identities', {
      query: {
        q: options.query,
        project_id: options.projectId,
        limit: options.limit ?? 100,
      },
    })
  }

  resolveExternalIdentityId(
    system: string,
    value: string,
    namespace = 'default',
  ): Promise<JsonObject> {
    return this.request('GET', 'identity-external-ids/resolve', {
      query: { system, namespace, value },
    })
  }

  addExternalIdentityId(
    identityId: string,
    input: {
      system: string
      value: string
      namespace?: string
      url?: string
      metadata?: JsonObject
      verified?: boolean
      idempotencyKey?: string
    },
  ): Promise<JsonObject> {
    return this.request('POST', `identities/${identityId}/external-ids`, {
      body: {
        system: input.system,
        namespace: input.namespace ?? 'default',
        value: input.value,
        url: input.url ?? null,
        metadata_json: input.metadata ?? {},
        verified: input.verified ?? false,
      },
      idempotencyKey:
        input.idempotencyKey ?? automaticIdempotencyKey('external-identity-id'),
    })
  }

  listFaceReplacements(projectId?: string): Promise<JsonObject[]> {
    return this.request('GET', 'face-replacements', {
      query: { project_id: projectId },
    })
  }

  executeFaceReplacement(
    requestId: string,
    options: { engine?: string; idempotencyKey?: string } = {},
  ): Promise<Job> {
    return this.request('POST', `face-replacements/${requestId}/execute`, {
      body: { engine: options.engine ?? null },
      idempotencyKey: options.idempotencyKey ?? automaticIdempotencyKey('face-replacement'),
    })
  }

  listWorkflowRecipes(options: {
    projectId?: string
    active?: boolean
  } = {}): Promise<WorkflowRecipe[]> {
    return this.request('GET', 'automation/recipes', {
      query: { project_id: options.projectId, active: options.active },
    })
  }

  createWorkflowRecipe(
    projectId: string,
    name: string,
    steps: WorkflowStep[],
    options: { description?: string; idempotencyKey?: string } = {},
  ): Promise<WorkflowRecipe> {
    return this.request('POST', 'automation/recipes', {
      body: {
        project_id: projectId,
        name,
        description: options.description ?? '',
        steps,
      },
      idempotencyKey: options.idempotencyKey ?? automaticIdempotencyKey('workflow-recipe'),
    })
  }

  runWorkflowRecipe(
    recipeId: string,
    options: { targetMediaId?: string; idempotencyKey?: string } = {},
  ): Promise<WorkflowRun> {
    return this.request('POST', `automation/recipes/${recipeId}/runs`, {
      body: { target_media_id: options.targetMediaId ?? null },
      idempotencyKey: options.idempotencyKey ?? automaticIdempotencyKey('workflow-run'),
    })
  }

  listWorkflowRuns(options: {
    recipeId?: string
    status?: string
    limit?: number
  } = {}): Promise<WorkflowRun[]> {
    return this.request('GET', 'automation/runs', {
      query: {
        recipe_id: options.recipeId,
        status: options.status,
        limit: options.limit ?? 100,
      },
    })
  }
}
