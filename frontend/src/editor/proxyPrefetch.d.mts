import type { AssetOut, TimelineClip } from '../lib/api'

export type PlaybackQuality = 'auto' | 'adaptive' | 'proxy' | 'original'

export function choosePlaybackAsset(
  assets: AssetOut[],
  quality?: PlaybackQuality,
): AssetOut | null

export function upcomingMediaIds(
  clips: TimelineClip[],
  playheadFrame: number,
  limit?: number,
): string[]

export function prefetchAssetHead(
  url: string,
  fetcher: typeof fetch,
  options?: { bytes?: number; signal?: AbortSignal },
): Promise<number>
