// Ear-first curation: play a speaker's best speech slice in place, so identity
// decisions (rename, match, merge) never happen blind.

import { useEffect, useRef, useState } from 'react'
import { api, audioUrl } from '../lib/api'
import type { SpeakerSampleOut } from '../lib/api'
import { showToast } from '../lib/toast'

// Only one audition plays at a time, across every button on the page.
let stopActive: (() => void) | null = null

type Phase = 'idle' | 'loading' | 'playing'

export function AuditionButton({
  samplePath,
  sample: suppliedSample,
  title = 'Play a speech sample',
  className = '',
}: {
  /** API path returning a sample, or an already-known exact segment. */
  samplePath?: string
  sample?: SpeakerSampleOut
  title?: string
  className?: string
}) {
  const [phase, setPhase] = useState<Phase>('idle')
  const audioRef = useRef<HTMLAudioElement | null>(null)

  const stop = () => {
    const audio = audioRef.current
    if (audio) {
      // Releasing the source can dispatch an error/abort event in some browsers.
      // Detach our handlers first so an intentional stop is not reported as a
      // playback failure. Genuine media errors still reach onerror below.
      audio.onloadedmetadata = null
      audio.ontimeupdate = null
      audio.onended = null
      audio.onerror = null
      audio.pause()
      audio.removeAttribute('src')
      audio.load()
      audioRef.current = null
    }
    if (stopActive === stop) stopActive = null
    setPhase('idle')
  }

  const stopRef = useRef(stop)
  stopRef.current = stop
  useEffect(() => () => stopRef.current(), [])

  const play = async () => {
    stopActive?.()
    setPhase('loading')
    let sample: SpeakerSampleOut
    if (suppliedSample) {
      sample = suppliedSample
    } else if (!samplePath) {
      setPhase('idle')
      showToast('err', 'No playable audio was provided for this sample.')
      return
    } else {
      try {
        sample = await api.get<SpeakerSampleOut>(samplePath)
      } catch {
        setPhase('idle')
      showToast('err', 'No playable sample for this speaker yet — diarize media first.')
        return
      }
    }
    const audio = new Audio(audioUrl(sample.media_file_id, 'proxy_wav'))
    audio.preload = 'metadata'
    audioRef.current = audio
    stopActive = stop
    const startS = sample.start_ms / 1000
    const endS = sample.end_ms / 1000
    audio.onloadedmetadata = () => {
      audio.currentTime = startS
      void audio.play().then(() => setPhase('playing')).catch(() => stop())
    }
    audio.ontimeupdate = () => {
      if (audio.currentTime >= endS) stop()
    }
    audio.onended = stop
    audio.onerror = () => {
      stop()
      showToast('err', 'Could not load audio for this sample.')
    }
  }

  return (
    <button
      type="button"
      className={`inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-edge bg-panel2 text-[10px] leading-none text-zinc-300 transition-colors hover:border-violet-400/60 hover:text-violet-200 ${
        phase === 'playing' ? 'border-violet-400/60 text-violet-200' : ''
      } ${className}`}
      title={phase === 'playing' ? 'Stop' : title}
      aria-label={phase === 'playing' ? 'Stop sample playback' : title}
      onClick={(event) => {
        event.stopPropagation()
        if (phase === 'playing') stop()
        else if (phase === 'idle') void play()
      }}
    >
      {phase === 'loading' ? '…' : phase === 'playing' ? '■' : '▶'}
    </button>
  )
}
