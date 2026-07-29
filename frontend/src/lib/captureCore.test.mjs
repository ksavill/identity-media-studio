import assert from 'node:assert/strict'
import test from 'node:test'
import {
  captureExtension,
  capturePreset,
  captureStartBlockers,
  selectCaptureMime,
} from './captureCore.mjs'

test('capture presets keep camera and display video mutually exclusive', () => {
  assert.deepEqual(capturePreset('meeting'), {
    microphone: true,
    camera: false,
    display: true,
    system_audio: true,
  })
  assert.deepEqual(capturePreset('interview'), {
    microphone: true,
    camera: true,
    display: false,
    system_audio: false,
  })
})

test('start gate validates recording source combinations', () => {
  const blockers = captureStartBlockers({
    sources: {
      microphone: false,
      camera: false,
      display: false,
      system_audio: true,
    },
  })
  assert.equal(blockers.length, 2)
  assert.match(blockers.join(' '), /recording source/)
})

test('MIME selection is ordered and extensions match the selected container', () => {
  const supported = new Set(['video/webm;codecs=vp8,opus', 'video/webm'])
  assert.equal(
    selectCaptureMime(true, (candidate) => supported.has(candidate)),
    'video/webm;codecs=vp8,opus',
  )
  assert.equal(captureExtension('audio/mp4', false), 'm4a')
  assert.equal(captureExtension('video/webm', true), 'webm')
})
