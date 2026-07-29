export interface EditorSearchRangeHit {
  start_ms?: number | null
  end_ms?: number | null
}

export interface EditorBinMedia {
  kind: string
}

export function searchHitSourceRange(
  hit: EditorSearchRangeHit,
  durationMs: number | null | undefined,
): { startMs: number; endMs: number } | null

export function editorCollectionMedia<T extends EditorBinMedia>(
  allMedia: T[],
  collectionMedia: T[],
  collectionId: string,
): T[]
