import assert from 'node:assert/strict'
import test from 'node:test'

import { lowTranscriptionConfidenceIssue } from './transcriptionQa.mjs'

test('low ASR confidence becomes exact jumpable review evidence', () => {
  const issue = lowTranscriptionConfidenceIssue({
    start_ms: 1250,
    label: 'SPEAKER_01',
    text: 'uncertain phrase',
    transcription_confidence: 0.41,
  })
  assert.equal(issue?.kind, 'low_transcription_confidence')
  assert.equal(issue?.at_ms, 1250)
  assert.match(issue?.detail ?? '', /41%/)
  assert.equal(
    lowTranscriptionConfidenceIssue({
      start_ms: 0,
      label: 'SPEAKER_00',
      text: 'reviewed phrase',
      transcription_confidence: 0.9,
    }),
    null,
  )
  assert.equal(
    lowTranscriptionConfidenceIssue({
      start_ms: 0,
      label: 'SPEAKER_00',
      text: 'manual text',
      transcription_confidence: null,
    }),
    null,
  )
})
