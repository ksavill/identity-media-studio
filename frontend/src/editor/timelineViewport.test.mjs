import assert from 'node:assert/strict'
import test from 'node:test'
import { timelineWheelDelta, zoomTimelineViewport } from './timelineViewport.mjs'

test('plain wheel gestures are owned by a hovered editor time surface', () => {
  assert.equal(timelineWheelDelta({
    deltaX: 0,
    deltaY: -100,
    ctrlKey: false,
    metaKey: false,
  }), -100)
  assert.equal(timelineWheelDelta({
    deltaX: 40,
    deltaY: 0,
    ctrlKey: false,
    metaKey: false,
  }), 40)
})

test('plain wheel up zooms in while preserving the time under the cursor', () => {
  const before = { start_ms: 2_000, end_ms: 12_000 }
  const anchorRatio = 0.25
  const anchorBefore = before.start_ms + (before.end_ms - before.start_ms) * anchorRatio
  const after = zoomTimelineViewport({
    totalMs: 20_000,
    viewStartMs: before.start_ms,
    viewEndMs: before.end_ms,
    anchorRatio,
    delta: -100,
  })
  const anchorAfter = after.start_ms + (after.end_ms - after.start_ms) * anchorRatio

  assert.ok(after.end_ms - after.start_ms < before.end_ms - before.start_ms)
  assert.ok(Math.abs(anchorAfter - anchorBefore) <= 1)
})

test('plain wheel down zooms out and clamps at the full media duration', () => {
  assert.deepEqual(zoomTimelineViewport({
    totalMs: 10_000,
    viewStartMs: 1_000,
    viewEndMs: 9_000,
    anchorRatio: 0.5,
    delta: 100,
  }), {
    start_ms: 0,
    end_ms: 10_000,
  })
})

test('wheel zoom respects the minimum viewport and clamps cursor anchors', () => {
  assert.deepEqual(zoomTimelineViewport({
    totalMs: 10_000,
    viewStartMs: 2_000,
    viewEndMs: 2_500,
    anchorRatio: -2,
    delta: -100,
  }), {
    start_ms: 2_000,
    end_ms: 2_500,
  })
})
