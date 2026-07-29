export const CAPTURE_PRESETS = Object.freeze({
  podcast: Object.freeze({ microphone: true, camera: false, display: false, system_audio: false }),
  meeting: Object.freeze({ microphone: true, camera: false, display: true, system_audio: true }),
  interview: Object.freeze({ microphone: true, camera: true, display: false, system_audio: false }),
  camera: Object.freeze({ microphone: true, camera: true, display: false, system_audio: false }),
  screen: Object.freeze({ microphone: true, camera: false, display: true, system_audio: false }),
  voice_note: Object.freeze({ microphone: true, camera: false, display: false, system_audio: false }),
})

export function capturePreset(kind) {
  const preset = CAPTURE_PRESETS[kind]
  if (!preset) throw new Error(`Unknown capture kind: ${kind}`)
  return { ...preset }
}

export function captureStartBlockers({ sources }) {
  const blockers = []
  if (!(sources.microphone || sources.camera || sources.display)) {
    blockers.push('Select at least one recording source.')
  }
  if (sources.system_audio && !sources.display) {
    blockers.push('System or tab audio requires screen/window/tab capture.')
  }
  if (sources.camera && sources.display) {
    blockers.push('Choose camera or display video; picture-in-picture capture is not supported yet.')
  }
  return blockers
}

export function selectCaptureMime(hasVideo, isSupported) {
  const candidates = hasVideo
    ? [
        'video/webm;codecs=vp9,opus',
        'video/webm;codecs=vp8,opus',
        'video/webm',
        'video/mp4',
      ]
    : [
        'audio/webm;codecs=opus',
        'audio/webm',
        'audio/mp4',
        'audio/ogg;codecs=opus',
      ]
  return candidates.find((candidate) => isSupported(candidate)) ?? ''
}

export function captureExtension(mimeType, hasVideo) {
  if (mimeType.includes('mp4')) return hasVideo ? 'mp4' : 'm4a'
  if (mimeType.includes('ogg')) return 'ogg'
  return 'webm'
}
