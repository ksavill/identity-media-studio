import assert from 'node:assert/strict'
import test from 'node:test'
import { CAPTION_QA_PROFILE, captionIssues } from './captionQa.mjs'

test('caption QA reports duration, layout, speed, and line-count failures', () => {
  const issues = captionIssues({
    start_ms: 0,
    end_ms: 500,
    text: 'This first caption line is intentionally longer than forty-two characters.\n'
      + 'Second line\nThird line',
  })
  assert.deepEqual(issues.map((issue) => issue.kind), [
    'caption_duration',
    'caption_line',
    'caption_speed',
    'caption_lines',
  ])
  assert.equal(CAPTION_QA_PROFILE.maxCharactersPerLine, 42)
})

test('caption QA accepts readable two-line cues and ignores empty transcript spans', () => {
  assert.deepEqual(captionIssues({
    start_ms: 0,
    end_ms: 3000,
    text: 'A readable first line\nand a concise second line',
  }), [])
  assert.deepEqual(captionIssues({
    start_ms: 0,
    end_ms: 50,
    text: null,
  }), [])
})
