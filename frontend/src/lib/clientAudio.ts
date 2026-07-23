const OPFS_PREFIX = 'studio-upload-'

export function extractedAudioStorageName(taskId: string): string {
  return `${OPFS_PREFIX}${taskId}.webm`
}

async function opfsRoot(): Promise<FileSystemDirectoryHandle> {
  if (!navigator.storage?.getDirectory) {
    throw new Error('This browser does not support persistent local upload storage.')
  }
  return navigator.storage.getDirectory()
}

export async function loadExtractedAudio(taskId: string): Promise<File | null> {
  try {
    const handle = await (await opfsRoot()).getFileHandle(extractedAudioStorageName(taskId))
    return await handle.getFile()
  } catch {
    return null
  }
}

export async function removeExtractedAudio(taskId: string): Promise<void> {
  try {
    await (await opfsRoot()).removeEntry(extractedAudioStorageName(taskId))
  } catch {
    // The browser may not support OPFS, or the task may already be cleaned up.
  }
}

export async function extractAudioFromVideo(
  taskId: string,
  file: File,
  onProgress: (progress: number) => void,
): Promise<File> {
  const {
    ALL_FORMATS,
    BlobSource,
    Conversion,
    Input,
    Output,
    StreamTarget,
    WebMOutputFormat,
  } = await import('mediabunny')

  const input = new Input({ source: new BlobSource(file), formats: ALL_FORMATS })
  const audioTrack = await input.getPrimaryAudioTrack()
  if (!audioTrack) {
    input.dispose()
    throw new Error('The selected video does not contain an audio track.')
  }

  const root = await opfsRoot()
  const handle = await root.getFileHandle(extractedAudioStorageName(taskId), { create: true })
  const writable = await handle.createWritable()
  const output = new Output({
    format: new WebMOutputFormat(),
    target: new StreamTarget(writable, { chunked: true, chunkSize: 8 * 1024 * 1024 }),
  })
  const conversion = await Conversion.init({
    input,
    output,
    tracks: 'primary',
    video: { discard: true },
    audio: {
      codec: 'opus',
      bitrate: 96_000,
      numberOfChannels: Math.min(2, await audioTrack.getNumberOfChannels()),
      sampleRate: 48_000,
    },
    tags: {},
  })
  if (!conversion.isValid) {
    input.dispose()
    await writable.abort()
    await removeExtractedAudio(taskId)
    throw new Error('This browser cannot decode the video audio codec. Upload the original video instead.')
  }
  conversion.onProgress = (progress) => onProgress(Math.min(Math.max(progress, 0), 1))
  try {
    await conversion.execute()
  } catch (error) {
    await removeExtractedAudio(taskId)
    throw error
  } finally {
    input.dispose()
  }
  const extracted = await handle.getFile()
  if (extracted.size === 0) throw new Error('Client-side audio extraction produced an empty file.')
  return extracted
}
