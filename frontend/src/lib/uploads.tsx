import { createContext, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import type { ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, ApiError, getSessionExpired, subscribeSessionState } from './api'
import type { MediaOut, UploadSessionOut } from './api'
import { bytesToMB } from './format'
import { extractAudioFromVideo, loadExtractedAudio, removeExtractedAudio } from './clientAudio'
import { clearCaptureChunks, loadCaptureBlob } from './captureStorage'

type UploadStatus =
  | 'queued'
  | 'extracting'
  | 'uploading'
  | 'finalizing'
  | 'paused-auth'
  | 'needs-file'
  | 'complete'
  | 'error'

interface UploadTask {
  id: string
  projectId: string
  originalName: string
  sourceSize: number
  sourceLastModified: number
  sourceType: string
  isVideo: boolean
  extractAudio: boolean
  processAfterUpload: boolean
  extractedReady: boolean
  uploadName: string
  uploadSize: number
  uploadType: string
  sessionId: string | null
  uploadedBytes: number
  status: UploadStatus
  progress: number
  error: string | null
  captureSessionId: string | null
}

interface UploadContextValue {
  tasks: UploadTask[]
  enqueue(
    projectId: string,
    files: File[],
    extractVideoAudio: boolean,
    processAfterUpload: boolean,
  ): void
  enqueueCapture(projectId: string, file: File, captureSessionId: string): void
  openManager(): void
  busyForProject(projectId: string): boolean
}

const STORAGE_KEY = 'studio.uploads.v1'
const UploadContext = createContext<UploadContextValue | null>(null)

function isVideo(file: File): boolean {
  if (file.type.toLowerCase().startsWith('video/')) return true
  return new Set(['avi', 'm4v', 'mkv', 'mov', 'mp4', 'webm'])
    .has(file.name.split('.').pop()?.toLowerCase() ?? '')
}

function extractedName(name: string): string {
  const dot = name.lastIndexOf('.')
  return `${dot > 0 ? name.slice(0, dot) : name}.audio.webm`
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

export function UploadProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const sessionExpired = useSyncExternalStore(
    subscribeSessionState,
    getSessionExpired,
    () => false,
  )
  const [tasks, setTasks] = useState<UploadTask[]>([])
  const [open, setOpen] = useState(false)
  const [hydrated, setHydrated] = useState(false)
  const files = useRef(new Map<string, File>())
  const active = useRef(false)
  const activeTaskId = useRef<string | null>(null)
  const canceled = useRef(new Set<string>())

  const update = (id: string, patch: Partial<UploadTask>) => {
    setTasks((current) => current.map((task) => task.id === id ? { ...task, ...patch } : task))
  }

  useEffect(() => {
    let disposed = false
    const restore = async () => {
      let stored: UploadTask[] = []
      try {
        stored = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? '[]') as UploadTask[]
      } catch {
        window.localStorage.removeItem(STORAGE_KEY)
      }
      const restored = await Promise.all(stored.map(async (task) => {
        task.captureSessionId ??= null
        task.processAfterUpload ??= false
        if (task.status === 'complete') return task
        if (task.captureSessionId) {
          const blob = await loadCaptureBlob(task.captureSessionId, task.uploadType)
          if (blob) {
            files.current.set(
              task.id,
              new File([blob], task.uploadName, { type: task.uploadType }),
            )
            return { ...task, status: 'queued' as const, error: null }
          }
        }
        if (task.extractAudio && task.extractedReady) {
          const file = await loadExtractedAudio(task.id)
          if (file) {
            files.current.set(task.id, file)
            return { ...task, status: 'queued' as const, error: null }
          }
        }
        return {
          ...task,
          status: 'needs-file' as const,
          error: 'Select the original file again to resume this upload.',
        }
      }))
      if (!disposed) {
        setTasks(restored)
        setHydrated(true)
      }
    }
    void restore()
    return () => { disposed = true }
  }, [])

  useEffect(() => {
    if (hydrated) window.localStorage.setItem(STORAGE_KEY, JSON.stringify(tasks))
  }, [hydrated, tasks])

  useEffect(() => {
    if (!sessionExpired) {
      setTasks((current) => current.map((task) =>
        task.status === 'paused-auth'
          ? { ...task, status: 'queued', error: null }
          : task,
      ))
    }
  }, [sessionExpired])

  const runTask = async (initial: UploadTask) => {
    active.current = true
    activeTaskId.current = initial.id
    const id = initial.id
    let sessionIdForCleanup = initial.sessionId
    try {
      let task = initial
      let file = files.current.get(id)
      if (!file && task.extractAudio && task.extractedReady) {
        file = await loadExtractedAudio(id) ?? undefined
        if (file) files.current.set(id, file)
      }
      if (!file) {
        update(id, { status: 'needs-file', error: 'Select the original file again to resume this upload.' })
        return
      }

      if (task.isVideo && task.extractAudio && !task.extractedReady) {
        update(id, { status: 'extracting', progress: 0.01, error: null })
        const extracted = await extractAudioFromVideo(id, file, (progress) => {
          update(id, { progress: progress * 0.35 })
        })
        file = extracted
        files.current.set(id, extracted)
        task = {
          ...task,
          extractedReady: true,
          uploadName: extractedName(task.originalName),
          uploadSize: extracted.size,
          uploadType: 'audio/webm',
        }
        update(id, task)
      }
      if (canceled.current.has(id)) return

      let session: UploadSessionOut | null = null
      if (task.sessionId) {
        try {
          session = await api.get<UploadSessionOut>(`/media/uploads/${task.sessionId}`)
        } catch (error) {
          if (error instanceof ApiError && error.status === 404) {
            task = { ...task, sessionId: null, uploadedBytes: 0 }
          } else {
            throw error
          }
        }
      }
      if (!session) {
        session = await api.post<UploadSessionOut>(`/projects/${task.projectId}/media/uploads`, {
          display_name: task.originalName,
          filename: task.uploadName,
          content_type: task.uploadType || 'application/octet-stream',
          size_bytes: file.size,
          source_size_bytes: task.sourceSize,
          keep_video: task.isVideo && !task.extractAudio,
          client_audio_extracted: task.isVideo && task.extractAudio,
          process_after_upload: task.processAfterUpload,
          capture_session_id: task.captureSessionId,
        })
        task = { ...task, sessionId: session.id, uploadSize: file.size }
        sessionIdForCleanup = session.id
        update(id, { sessionId: session.id, uploadSize: file.size })
      }

      let offset = session.uploaded_bytes
      const uploadStart = task.extractAudio ? 0.35 : 0
      const uploadSpan = task.extractAudio ? 0.6 : 0.95
      update(id, {
        status: 'uploading',
        uploadedBytes: offset,
        progress: uploadStart + uploadSpan * (offset / file.size),
        error: null,
      })
      while (offset < file.size) {
        if (canceled.current.has(id)) return
        const end = Math.min(offset + session.chunk_size, file.size)
        session = await api.putChunk<UploadSessionOut>(
          `/media/uploads/${session.id}`,
          file.slice(offset, end),
          offset,
        )
        offset = session.uploaded_bytes
        update(id, {
          uploadedBytes: offset,
          progress: uploadStart + uploadSpan * (offset / file.size),
        })
      }
      if (canceled.current.has(id)) return
      update(id, { status: 'finalizing', progress: 0.97 })
      await api.post<MediaOut>(`/media/uploads/${session.id}/complete`)
      update(id, { status: 'complete', progress: 1, uploadedBytes: file.size, error: null })
      files.current.delete(id)
      await removeExtractedAudio(id)
      if (task.captureSessionId) {
        await clearCaptureChunks(task.captureSessionId).catch(() => undefined)
      }
      void queryClient.invalidateQueries({ queryKey: ['project-media', task.projectId] })
      void queryClient.invalidateQueries({ queryKey: ['jobs'] })
    } catch (error) {
      if (error instanceof ApiError && error.status === 401 && getSessionExpired()) {
        update(id, { status: 'paused-auth', error: null })
      } else {
        update(id, { status: 'error', error: errorMessage(error) })
      }
    } finally {
      if (canceled.current.has(id) && sessionIdForCleanup) {
        void api.del<void>(`/media/uploads/${sessionIdForCleanup}`).catch(() => undefined)
      }
      active.current = false
      activeTaskId.current = null
      canceled.current.delete(id)
      setTasks((current) => [...current])
    }
  }

  useEffect(() => {
    if (!hydrated || active.current) return
    const next = tasks.find((task) => task.status === 'queued')
    if (next) void runTask(next)
    // runTask intentionally reads a snapshot and serializes the queue one task at a time.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hydrated, tasks])

  const enqueue = (
    projectId: string,
    selected: File[],
    extractVideoAudio: boolean,
    processAfterUpload: boolean,
  ) => {
    const additions = selected.map((file): UploadTask => {
      const id = crypto.randomUUID()
      const video = isVideo(file)
      files.current.set(id, file)
      return {
        id,
        projectId,
        originalName: file.name,
        sourceSize: file.size,
        sourceLastModified: file.lastModified,
        sourceType: file.type,
        isVideo: video,
        extractAudio: video && extractVideoAudio,
        processAfterUpload,
        extractedReady: false,
        uploadName: file.name,
        uploadSize: file.size,
        uploadType: file.type,
        sessionId: null,
        uploadedBytes: 0,
        status: 'queued',
        progress: 0,
        error: null,
        captureSessionId: null,
      }
    })
    setTasks((current) => [...current.filter((task) => task.status !== 'complete'), ...additions])
  }

  const enqueueCapture = (
    projectId: string,
    file: File,
    captureSessionId: string,
  ) => {
    const id = crypto.randomUUID()
    files.current.set(id, file)
    setTasks((current) => [
      ...current.filter((task) => task.status !== 'complete'),
      {
        id,
        projectId,
        originalName: file.name,
        sourceSize: file.size,
        sourceLastModified: file.lastModified,
        sourceType: file.type,
        isVideo: isVideo(file),
        extractAudio: false,
        processAfterUpload: false,
        extractedReady: false,
        uploadName: file.name,
        uploadSize: file.size,
        uploadType: file.type || 'application/octet-stream',
        sessionId: null,
        uploadedBytes: 0,
        status: 'queued',
        progress: 0,
        error: null,
        captureSessionId,
      },
    ])
  }

  const retry = (task: UploadTask) => {
    update(task.id, { status: 'queued', error: null })
  }

  const resumeWithFile = (task: UploadTask, file: File) => {
    if (file.name !== task.originalName || file.size !== task.sourceSize) {
      update(task.id, { error: `Choose the original ${task.originalName} (${bytesToMB(task.sourceSize)}).` })
      return
    }
    files.current.set(task.id, file)
    update(task.id, {
      status: 'queued',
      error: null,
      extractedReady: false,
      uploadName: file.name,
      uploadSize: file.size,
      uploadType: file.type,
    })
  }

  const uploadOriginal = (task: UploadTask) => {
    void removeExtractedAudio(task.id)
    update(task.id, {
      extractAudio: false,
      extractedReady: false,
      uploadName: task.originalName,
      uploadSize: task.sourceSize,
      uploadType: task.sourceType,
      sessionId: null,
      uploadedBytes: 0,
      status: files.current.has(task.id) ? 'queued' : 'needs-file',
      error: files.current.has(task.id) ? null : 'Select the original video to upload it directly.',
    })
  }

  const cancel = (task: UploadTask) => {
    canceled.current.add(task.id)
    if (task.sessionId && activeTaskId.current !== task.id) {
      void api.del<void>(`/media/uploads/${task.sessionId}`).catch(() => undefined)
    }
    files.current.delete(task.id)
    void removeExtractedAudio(task.id)
    setTasks((current) => current.filter((item) => item.id !== task.id))
  }

  const clearCompleted = () => {
    setTasks((current) => current.filter((task) => task.status !== 'complete'))
  }

  const value = useMemo<UploadContextValue>(() => ({
    tasks,
    enqueue,
    enqueueCapture,
    openManager: () => setOpen(true),
    busyForProject: (projectId) => tasks.some(
      (task) => task.projectId === projectId && !['complete', 'error', 'needs-file'].includes(task.status),
    ),
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [tasks])

  const pending = tasks.filter((task) => task.status !== 'complete').length
  return (
    <UploadContext.Provider value={value}>
      {children}
      {tasks.length > 0 && !open ? (
        <button
          type="button"
          className="fixed right-4 bottom-12 z-50 rounded-full border border-violet-400/40 bg-panel px-4 py-2 text-xs font-medium text-violet-200 shadow-xl hover:bg-panel2"
          onClick={() => setOpen(true)}
        >
          Uploads {pending > 0 ? `(${pending})` : '✓'}
        </button>
      ) : null}
      {open ? (
        <div className="fixed inset-0 z-[90] flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm">
          <section role="dialog" aria-modal="true" aria-label="Upload manager" className="card flex max-h-[80vh] w-full max-w-2xl flex-col overflow-hidden shadow-2xl">
            <header className="flex items-center gap-3 border-b border-edge px-5 py-4">
              <div>
                <h2 className="font-semibold text-zinc-100">Uploads</h2>
                <p className="text-xs text-zinc-500">Uploads continue while this window is minimized.</p>
              </div>
              <button type="button" className="btn ml-auto" onClick={() => setOpen(false)}>Minimize</button>
            </header>
            <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-4">
              {tasks.map((task) => {
                const percent = Math.round(task.progress * 100)
                return (
                  <div key={task.id} className="rounded-lg border border-edge bg-ink/50 p-3">
                    <div className="flex items-start gap-3">
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-sm font-medium text-zinc-200" title={task.originalName}>{task.originalName}</div>
                        <div className="mt-0.5 text-[11px] text-zinc-500">
                          {task.status === 'extracting' ? 'Extracting audio in this browser'
                            : task.status === 'uploading' ? `Uploading ${bytesToMB(task.uploadedBytes)} of ${bytesToMB(task.uploadSize)}`
                              : task.status === 'finalizing' ? 'Finalizing and queuing ingest'
                                : task.status === 'paused-auth' ? 'Paused until you sign in again'
                                : task.status === 'needs-file' ? 'Waiting for source file'
                                  : task.status === 'complete' ? task.processAfterUpload
                                    ? 'Upload complete — pipeline will start after ingest'
                                    : 'Upload complete — ingest queued'
                                    : task.status === 'error' ? 'Upload needs attention'
                                      : 'Queued'}
                          {task.isVideo && task.extractAudio ? ' · audio only' : ''}
                        </div>
                      </div>
                      <span className="font-mono text-xs text-zinc-400">{percent}%</span>
                    </div>
                    <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-edge2" role="progressbar" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}>
                      <div className={`h-full rounded-full transition-[width] ${task.status === 'error' ? 'bg-red-400' : 'bg-violet-400'}`} style={{ width: `${percent}%` }} />
                    </div>
                    {task.error ? <div className="mt-2 text-xs text-red-300">{task.error}</div> : null}
                    <div className="mt-2 flex flex-wrap justify-end gap-1.5">
                      {task.status === 'needs-file' ? (
                        <label className="btn cursor-pointer">
                          Select file to resume
                          <input type="file" className="hidden" onChange={(event) => {
                            const file = event.target.files?.[0]
                            if (file) resumeWithFile(task, file)
                            event.target.value = ''
                          }} />
                        </label>
                      ) : null}
                      {task.status === 'error' ? <button type="button" className="btn" onClick={() => retry(task)}>Retry</button> : null}
                      {task.status === 'error' && task.isVideo && task.extractAudio && !task.extractedReady ? <button type="button" className="btn" onClick={() => uploadOriginal(task)}>Upload original instead</button> : null}
                      {task.status !== 'complete' ? <button type="button" className="btn btn-danger" onClick={() => cancel(task)}>Cancel</button> : null}
                    </div>
                  </div>
                )
              })}
            </div>
            <footer className="flex justify-between border-t border-edge px-5 py-3">
              <button type="button" className="btn" disabled={!tasks.some((task) => task.status === 'complete')} onClick={clearCompleted}>Clear completed</button>
              <button type="button" className="btn btn-accent" onClick={() => setOpen(false)}>Done</button>
            </footer>
          </section>
        </div>
      ) : null}
    </UploadContext.Provider>
  )
}

// The provider and its tightly coupled hook intentionally share this module.
// oxlint-disable-next-line react/only-export-components
export function useUploads(): UploadContextValue {
  const value = useContext(UploadContext)
  if (!value) throw new Error('useUploads must be used inside UploadProvider')
  return value
}
