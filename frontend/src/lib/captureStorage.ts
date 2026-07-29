const DATABASE = 'identity-media-studio-capture-v1'
const STORE = 'chunks'

interface StoredChunk {
  key: string
  sessionId: string
  sequence: number
  blob: Blob
}

function openDatabase(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DATABASE, 1)
    request.onupgradeneeded = () => {
      const database = request.result
      if (!database.objectStoreNames.contains(STORE)) {
        const store = database.createObjectStore(STORE, { keyPath: 'key' })
        store.createIndex('sessionId', 'sessionId')
      }
    }
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(
      request.error ?? new Error('Capture storage is unavailable.'),
    )
  })
}

function requestResult<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(
      request.error ?? new Error('Capture storage failed.'),
    )
  })
}

export async function saveCaptureChunk(
  sessionId: string,
  sequence: number,
  blob: Blob,
): Promise<void> {
  const database = await openDatabase()
  try {
    const transaction = database.transaction(STORE, 'readwrite')
    transaction.objectStore(STORE).put({
      key: `${sessionId}:${sequence.toString().padStart(10, '0')}`,
      sessionId,
      sequence,
      blob,
    } satisfies StoredChunk)
    await new Promise<void>((resolve, reject) => {
      transaction.oncomplete = () => resolve()
      transaction.onerror = () => reject(
        transaction.error ?? new Error('Could not persist this recording chunk.'),
      )
      transaction.onabort = () => reject(
        transaction.error ?? new Error('Capture storage was aborted.'),
      )
    })
  } finally {
    database.close()
  }
}

export async function loadCaptureBlob(
  sessionId: string,
  mimeType: string,
): Promise<Blob | null> {
  const database = await openDatabase()
  try {
    const transaction = database.transaction(STORE, 'readonly')
    const index = transaction.objectStore(STORE).index('sessionId')
    const rows = await requestResult(
      index.getAll(IDBKeyRange.only(sessionId)),
    ) as StoredChunk[]
    if (rows.length === 0) return null
    rows.sort((left, right) => left.sequence - right.sequence)
    return new Blob(rows.map((row) => row.blob), { type: mimeType })
  } finally {
    database.close()
  }
}

export async function clearCaptureChunks(sessionId: string): Promise<void> {
  const database = await openDatabase()
  try {
    const transaction = database.transaction(STORE, 'readwrite')
    const index = transaction.objectStore(STORE).index('sessionId')
    const keys = await requestResult(index.getAllKeys(IDBKeyRange.only(sessionId)))
    for (const key of keys) transaction.objectStore(STORE).delete(key)
    await new Promise<void>((resolve, reject) => {
      transaction.oncomplete = () => resolve()
      transaction.onerror = () => reject(
        transaction.error ?? new Error('Could not clear capture storage.'),
      )
    })
  } finally {
    database.close()
  }
}

export async function clearAllCaptureChunks(): Promise<void> {
  await new Promise<void>((resolve) => {
    const request = indexedDB.deleteDatabase(DATABASE)
    request.onsuccess = () => resolve()
    request.onerror = () => resolve()
    request.onblocked = () => resolve()
  })
}
