import assert from 'node:assert/strict'
import test from 'node:test'

import {
  bladeClip,
  moveClip,
  muteSpeechRange,
  removeRange,
  rippleDeleteClip,
  rippleTrimOut,
  rollBoundary,
  slideClip,
  slipClip,
  snapFrame,
} from './editOperations.mjs'

function clip(id, timelineStart, sourceStart, sourceEnd, sourceLimit = 1_000) {
  return {
    id,
    media_file_id: id,
    asset_id: null,
    name: id,
    source_start_frame: sourceStart,
    source_end_frame: sourceEnd,
    timeline_start_frame: timelineStart,
    enabled: true,
    effects: [],
    transition_in: { type: 'cut', duration_ms: 0 },
    transition_out: { type: 'cut', duration_ms: 0 },
    metadata: { source_duration_frames: sourceLimit },
  }
}

test('blade preserves media duration and creates exact frame halves', () => {
  const result = bladeClip([clip('a', 10, 100, 200)], 'a', 50, 'b')
  assert.deepEqual(
    result.map((row) => [
      row.id,
      row.timeline_start_frame,
      row.source_start_frame,
      row.source_end_frame,
    ]),
    [
      ['a', 10, 100, 140],
      ['b', 50, 140, 200],
    ],
  )
})

test('ripple delete and trim close or expand downstream time', () => {
  const input = [clip('a', 0, 0, 20), clip('b', 20, 20, 40), clip('c', 40, 40, 60)]
  assert.deepEqual(
    rippleDeleteClip(input, 'b').map((row) => [row.id, row.timeline_start_frame]),
    [['a', 0], ['c', 20]],
  )
  assert.deepEqual(
    rippleTrimOut(input, 'a', 25).map((row) => [row.id, row.timeline_start_frame]),
    [['a', 0], ['b', 25], ['c', 45]],
  )
})

test('roll, slip, and slide preserve their professional invariants', () => {
  const input = [clip('a', 0, 10, 30), clip('b', 20, 40, 60), clip('c', 40, 70, 90)]
  const rolled = rollBoundary(input, 'a', 5)
  assert.deepEqual(
    rolled.map((row) => [
      row.id,
      row.timeline_start_frame,
      row.source_start_frame,
      row.source_end_frame,
    ]),
    [
      ['a', 0, 10, 35],
      ['b', 25, 45, 60],
      ['c', 40, 70, 90],
    ],
  )
  const slipped = slipClip(input, 'b', 3)
  assert.deepEqual(
    slipped.find((row) => row.id === 'b'),
    {
      ...slipped.find((row) => row.id === 'b'),
      source_start_frame: 43,
      source_end_frame: 63,
    },
  )
  const slid = slideClip(input, 'b', 4)
  assert.deepEqual(
    slid.map((row) => [
      row.id,
      row.timeline_start_frame,
      row.source_start_frame,
      row.source_end_frame,
    ]),
    [
      ['a', 0, 10, 34],
      ['b', 24, 40, 60],
      ['c', 44, 74, 90],
    ],
  )
})

test('snap and move choose deterministic edges and reject overlaps', () => {
  assert.equal(snapFrame(48, [0, 20, 50, 100], 3), 50)
  const input = [clip('a', 0, 0, 20), clip('b', 50, 0, 20)]
  assert.equal(moveClip(input, 'b', 22, true, 3)[1].timeline_start_frame, 20)
  assert.throws(() => moveClip(input, 'b', 10, false), /overlap/)
})

test('range lift leaves a gap and range extract ripples later material', () => {
  const input = [clip('a', 0, 0, 100), clip('b', 100, 0, 50)]
  let id = 0
  const lift = removeRange(input, 20, 40, false, () => `new-${id += 1}`)
  assert.deepEqual(
    lift.map((row) => [
      row.timeline_start_frame,
      row.source_start_frame,
      row.source_end_frame,
    ]),
    [[0, 0, 20], [40, 40, 100], [100, 0, 50]],
  )
  const extract = removeRange(input, 20, 40, true, () => `new-${id += 1}`)
  assert.deepEqual(
    extract.map((row) => [
      row.timeline_start_frame,
      row.source_start_frame,
      row.source_end_frame,
    ]),
    [[0, 0, 20], [20, 40, 100], [80, 0, 50]],
  )
})

test('selected speech muting binds to source frames and merges adjacent ranges', () => {
  const input = [clip('a', 10, 100, 200), clip('b', 110, 300, 350)]
  const first = muteSpeechRange(input, 20, 120)
  assert.deepEqual(
    first.map((row) => row.effects[0]?.parameters),
    [
      { source_start_frame: 110, source_end_frame: 200 },
      { source_start_frame: 300, source_end_frame: 310 },
    ],
  )
  const merged = muteSpeechRange(first, 15, 25)
  assert.deepEqual(
    merged[0].effects[0].parameters,
    { source_start_frame: 105, source_end_frame: 200 },
  )
  assert.throws(() => muteSpeechRange(input, 1_000, 1_100), /does not overlap/)
})
