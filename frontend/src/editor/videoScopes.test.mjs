import assert from 'node:assert/strict'
import test from 'node:test'

import { analyzeScopePixels } from './videoScopes.mjs'

test('video scopes produce deterministic RGB, luma, and chroma evidence', () => {
  const pixels = new Uint8ClampedArray([
    255, 0, 0, 255,
    0, 255, 0, 255,
    0, 0, 255, 255,
    255, 255, 255, 255,
  ])
  const result = analyzeScopePixels(pixels, 2, 2, 1)

  assert.equal(result.visiblePixels, 4)
  assert.equal(result.histogram.red[255], 2)
  assert.equal(result.histogram.red[0], 2)
  assert.equal(result.histogram.green[255], 2)
  assert.equal(result.histogram.blue[255], 2)
  assert.deepEqual(
    result.waveform.map((point) => Math.round(point.luma * 255)),
    [54, 182, 18, 255],
  )
  assert.ok(result.vectorscope.every((point) => (
    point.x >= 0 && point.x <= 1 && point.y >= 0 && point.y <= 1
  )))
})

test('video scopes reject malformed pixel buffers and ignore transparent pixels', () => {
  assert.throws(
    () => analyzeScopePixels(new Uint8ClampedArray(3), 1, 1),
    /length does not match/,
  )
  const result = analyzeScopePixels(
    new Uint8ClampedArray([12, 34, 56, 0]),
    1,
    1,
  )
  assert.equal(result.visiblePixels, 0)
  assert.equal(result.waveform.length, 0)
})
