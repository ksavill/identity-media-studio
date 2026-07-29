import assert from 'node:assert/strict'
import test from 'node:test'
import {
  estimateExtractedAudioBytes,
  uploadStorageEstimate,
} from './uploadStorageEstimate.mjs'

test('estimates browser-extracted Opus audio at the configured bitrate plus overhead', () => {
  assert.equal(estimateExtractedAudioBytes(60), 745_696)
  assert.equal(estimateExtractedAudioBytes(0), null)
  assert.equal(estimateExtractedAudioBytes(Number.NaN), null)
})

test('compares full originals with extracted video audio and exact non-video files', () => {
  assert.deepEqual(uploadStorageEstimate([
    { size: 100_000_000, isVideo: true, durationSeconds: 60 },
    { size: 5_000_000, isVideo: false },
  ]), {
    originalBytes: 105_000_000,
    audioOnlyBytes: 5_745_696,
    savingsBytes: 99_254_304,
    pendingVideoCount: 0,
    unavailableVideoCount: 0,
  })
})

test('does not present a false total while video duration is pending or unavailable', () => {
  const pending = uploadStorageEstimate([
    { size: 100, isVideo: true },
    { size: 50, isVideo: false },
  ])
  assert.equal(pending.audioOnlyBytes, null)
  assert.equal(pending.pendingVideoCount, 1)

  const unavailable = uploadStorageEstimate([
    { size: 100, isVideo: true, durationSeconds: null },
  ])
  assert.equal(unavailable.audioOnlyBytes, null)
  assert.equal(unavailable.unavailableVideoCount, 1)
})
