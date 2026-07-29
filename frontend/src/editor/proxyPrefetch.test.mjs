import assert from 'node:assert/strict'
import test from 'node:test'

import {
  choosePlaybackAsset,
  prefetchAssetHead,
  upcomingMediaIds,
} from './proxyPrefetch.mjs'

test('playback quality uses deterministic rendition fallback', () => {
  const assets = [
    { id: 'source', kind: 'source' },
    { id: 'proxy', kind: 'video_proxy' },
    { id: 'hls', kind: 'hls_playlist' },
  ]
  assert.equal(choosePlaybackAsset(assets, 'auto').id, 'hls')
  assert.equal(choosePlaybackAsset(assets, 'proxy').id, 'proxy')
  assert.equal(choosePlaybackAsset(assets, 'original').id, 'source')
  assert.equal(
    choosePlaybackAsset(assets.filter((asset) => asset.kind !== 'hls_playlist'), 'adaptive').id,
    'proxy',
  )
})

test('prefetch follows the playhead, excludes current media, and de-duplicates', () => {
  const clips = [
    {
      id: 'a',
      media_file_id: 'media-a',
      timeline_start_frame: 0,
      source_start_frame: 0,
      source_end_frame: 100,
    },
    {
      id: 'b',
      media_file_id: 'media-b',
      timeline_start_frame: 100,
      source_start_frame: 0,
      source_end_frame: 50,
    },
    {
      id: 'c',
      media_file_id: 'media-b',
      timeline_start_frame: 150,
      source_start_frame: 0,
      source_end_frame: 50,
    },
    {
      id: 'd',
      media_file_id: 'media-d',
      timeline_start_frame: 200,
      source_start_frame: 0,
      source_end_frame: 50,
    },
  ]
  assert.deepEqual(upcomingMediaIds(clips, 20, 2), ['media-b', 'media-d'])
  assert.deepEqual(upcomingMediaIds(clips, 175, 2), ['media-d'])
})

test('bounded prefetch requests only the opening proxy byte range', async () => {
  let request
  const fetcher = async (url, options) => {
    request = { url, options }
    return new Response(new Uint8Array([1, 2, 3, 4]), { status: 206 })
  }
  const received = await prefetchAssetHead(
    '/api/v1/assets/proxy/download?inline=true',
    fetcher,
    { bytes: 1024 },
  )
  assert.equal(received, 4)
  assert.equal(request.options.headers.Range, 'bytes=0-1023')
  assert.equal(request.options.credentials, 'include')
})
