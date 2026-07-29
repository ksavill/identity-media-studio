import { removeExtractedAudio } from './clientAudio'
import { clearAllCaptureChunks } from './captureStorage'

const UPLOADS_KEY = 'studio.uploads.v1'
const TIMELINE_PREFIX = 'studio.timeline-draft.'

export async function clearSensitiveClientStorage(): Promise<void> {
  let uploadTaskIds: string[] = []
  try {
    const rows = JSON.parse(window.localStorage.getItem(UPLOADS_KEY) ?? '[]') as Array<{
      id?: unknown
    }>
    uploadTaskIds = rows
      .map((row) => row.id)
      .filter((id): id is string => typeof id === 'string')
  } catch {
    // Corrupt persisted state is removed below.
  }

  window.localStorage.removeItem(UPLOADS_KEY)
  for (const storage of [window.localStorage, window.sessionStorage]) {
    for (let index = storage.length - 1; index >= 0; index -= 1) {
      const key = storage.key(index)
      if (key?.startsWith(TIMELINE_PREFIX)) storage.removeItem(key)
    }
  }
  await Promise.allSettled([
    ...uploadTaskIds.map((taskId) => removeExtractedAudio(taskId)),
    clearAllCaptureChunks(),
  ])
}
