import assert from 'node:assert/strict'
import test from 'node:test'

import {
  duplicateAsOverlap,
  overlapQaIssues,
  setOverlapGroupStatus,
} from './overlapQa.mjs'

function segment(eid, start, end, label, status = 'none') {
  return {
    eid,
    start_ms: start,
    end_ms: end,
    label,
    text: null,
    confidence: null,
    transcription_confidence: null,
    overlap_status: status,
    overlap_confidence: null,
  }
}

test('overlap QA distinguishes detected, confirmed, duplicate, and orphan evidence', () => {
  const detected = [
    segment('a', 0, 1000, 'A', 'detected'),
    segment('b', 500, 1200, 'B', 'detected'),
  ]
  assert.deepEqual(overlapQaIssues(detected).map((issue) => issue.kind), [
    'detected_overlap',
  ])
  const confirmed = setOverlapGroupStatus(detected, 'a', 'confirmed')
  assert.equal(overlapQaIssues(confirmed).length, 0)
  assert.deepEqual(
    overlapQaIssues([
      segment('a', 0, 1000, 'A'),
      segment('b', 500, 1200, 'A'),
      segment('c', 2000, 2500, 'C', 'confirmed'),
    ]).map((issue) => issue.kind),
    ['same_speaker_overlap', 'orphan_overlap'],
  )
})

test('overlap correction marks a connected group and can clear it', () => {
  const input = [
    segment('a', 0, 1000, 'A', 'detected'),
    segment('b', 500, 1200, 'B', 'detected'),
    segment('c', 1100, 1500, 'C', 'detected'),
  ]
  const confirmed = setOverlapGroupStatus(input, 'a', 'confirmed')
  assert.deepEqual(confirmed.map((row) => row.overlap_status), [
    'confirmed',
    'confirmed',
    'confirmed',
  ])
  const cleared = setOverlapGroupStatus(confirmed, 'b', 'none')
  assert.ok(cleared.every((row) => row.overlap_status === 'none'))
  assert.deepEqual(
    overlapQaIssues(cleared).map((issue) => issue.kind),
    ['unmarked_overlap', 'unmarked_overlap'],
  )
})

test('overlapping copy preserves source timing and clears copied transcript evidence', () => {
  const source = {
    ...segment('a', 100, 900, 'A'),
    text: 'source words',
    confidence: 0.9,
    transcription_confidence: 0.8,
  }
  const output = duplicateAsOverlap([source], 'a', 'B', 'copy')
  assert.equal(output.length, 2)
  assert.ok(output.every((row) => row.overlap_status === 'confirmed'))
  const copy = output.find((row) => row.eid === 'copy')
  assert.deepEqual(
    {
      start: copy.start_ms,
      end: copy.end_ms,
      label: copy.label,
      text: copy.text,
      confidence: copy.confidence,
    },
    { start: 100, end: 900, label: 'B', text: null, confidence: null },
  )
  assert.throws(
    () => duplicateAsOverlap([source], 'a', 'A', 'bad'),
    /different speaker/,
  )
})
