import assert from 'node:assert/strict'
import test from 'node:test'

import { editorCollectionMedia, searchHitSourceRange } from './binSelection.mjs'

test('search hit ranges preserve exact evidence bounds and add bounded transcript context', () => {
  assert.deepEqual(
    searchHitSourceRange({ start_ms: 2500, end_ms: 5100 }, 10_000),
    { startMs: 2500, endMs: 5100 },
  )
  assert.deepEqual(
    searchHitSourceRange({ start_ms: 9500 }, 10_000),
    { startMs: 9500, endMs: 10_000 },
  )
  assert.deepEqual(
    searchHitSourceRange({ start_ms: -25, end_ms: 0 }, 10_000),
    { startMs: 0, endMs: 1 },
  )
  assert.deepEqual(
    searchHitSourceRange({}, 10_000),
    { startMs: 0, endMs: 10_000 },
  )
  assert.equal(searchHitSourceRange({}, 0), null)
})

test('persistent editor collections replace but never broaden the project media bin', () => {
  const all = [
    { id: 'v1', kind: 'video' },
    { id: 'a1', kind: 'audio' },
    { id: 'c1', kind: 'compound' },
  ]
  const selected = [
    { id: 'v1', kind: 'video' },
    { id: 'a1', kind: 'audio' },
  ]
  assert.deepEqual(editorCollectionMedia(all, selected, ''), [all[0], all[2]])
  assert.deepEqual(editorCollectionMedia(all, selected, 'bin-1'), [selected[0]])
})
