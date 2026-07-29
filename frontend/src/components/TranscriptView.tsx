// Reading-mode transcript (the V3 comfort): speaker-colored paragraphs, click any
// line to seek the player, active segment follows the playhead.

import { useEffect, useMemo, useState } from 'react'
import type { RefObject } from 'react'
import type { SegmentOut } from '../lib/api'
import { msToClock } from '../lib/format'

interface Para {
  label: string
  color: string
  segments: SegmentOut[]
}

export function TranscriptView({
  segments,
  playerRef,
}: {
  segments: SegmentOut[]
  playerRef: RefObject<HTMLAudioElement | null>
}) {
  const [nowMs, setNowMs] = useState(-1)

  useEffect(() => {
    const el = playerRef.current
    if (!el) return
    const onTime = () => setNowMs(el.currentTime * 1000)
    el.addEventListener('timeupdate', onTime)
    return () => el.removeEventListener('timeupdate', onTime)
  }, [playerRef])

  const paras = useMemo(() => {
    const out: Para[] = []
    for (const s of segments) {
      if (!s.text) continue
      const label = s.speaker_label ?? '?'
      const last = out[out.length - 1]
      if (last && last.label === label) last.segments.push(s)
      else out.push({ label, color: s.speaker_color ?? '#71717a', segments: [s] })
    }
    return out
  }, [segments])

  if (paras.length === 0) {
    return (
      <div className="card px-4 py-6 text-center text-sm text-zinc-500">
        No transcript text yet — run a transcribe preset (or the fused diarize+transcribe).
      </div>
    )
  }

  const seek = (ms: number) => {
    const el = playerRef.current
    if (!el) return
    el.currentTime = ms / 1000
    void el.play()
  }

  return (
    <div className="card max-h-[28rem] space-y-4 overflow-y-auto px-5 py-4">
      {paras.map((p) => (
        <div key={p.segments[0].id} className="flex gap-3">
          <div className="w-28 shrink-0 pt-0.5 text-right">
            <span
              className="inline-block max-w-full truncate rounded px-1.5 py-0.5 text-[11px] font-semibold"
              style={{ backgroundColor: `${p.color}26`, color: p.color }}
              title={p.label}
            >
              {p.label}
            </span>
            <div className="mt-0.5 font-mono text-[10px] text-zinc-600">
              {msToClock(p.segments[0].start_ms)}
            </div>
            {p.segments[0].channel_index != null ? (
              <div
                className="mt-0.5 truncate text-[10px] text-sky-400/80"
                title={`Source audio channel ${p.segments[0].channel_index + 1}`}
              >
                {p.segments[0].channel_label ?? `Channel ${p.segments[0].channel_index + 1}`}
              </div>
            ) : null}
          </div>
          <p className="min-w-0 flex-1 text-sm leading-relaxed text-zinc-300">
            {p.segments.map((s) => {
              const active = nowMs >= s.start_ms && nowMs < s.end_ms
              if (s.words.length) {
                return (
                  <span key={s.id}>
                    {s.overlap_status !== 'none' ? (
                      <span
                        className="mr-1 rounded bg-amber-400/15 px-1 text-[10px] font-semibold text-amber-300"
                        title={`Overlapping speech ${s.overlap_status}`}
                      >
                        ↔ <span className="sr-only">overlapping speech</span>
                      </span>
                    ) : null}
                    {s.words.map((word, index) => {
                      const wordActive = nowMs >= word.start_ms && nowMs < word.end_ms
                      return (
                        <span key={`${s.id}-${word.start_ms}-${index}`}>
                          <button
                            className={`rounded-sm px-0.5 transition-colors hover:bg-violet-400/15 focus-visible:outline-2 focus-visible:outline-violet-300 ${
                              wordActive ? 'bg-violet-400/30 text-zinc-100' : ''
                            }`}
                            title={`${msToClock(word.start_ms, true)} · ${word.alignment.replaceAll('_', ' ')}${word.confidence == null ? '' : ` · ${Math.round(word.confidence * 100)}%`}`}
                            type="button"
                            onClick={() => seek(word.start_ms)}
                          >
                            {word.text}
                          </button>{' '}
                        </span>
                      )
                    })}
                  </span>
                )
              }
              return (
                <button
                  key={s.id}
                  onClick={() => seek(s.start_ms)}
                  title={`${msToClock(s.start_ms, true)} — click to play`}
                  className={`rounded-sm px-0.5 transition-colors hover:bg-violet-400/15 focus-visible:outline-2 focus-visible:outline-violet-300 ${
                    active ? 'bg-violet-400/25 text-zinc-100' : ''
                  }`}
                >
                  {s.overlap_status !== 'none' ? (
                    <span
                      className="mr-1 rounded bg-amber-400/15 px-1 text-[10px] font-semibold text-amber-300"
                      title={`Overlapping speech ${s.overlap_status}`}
                    >
                      ↔ <span className="sr-only">overlapping speech</span>
                    </span>
                  ) : null}
                  {s.text}{' '}
                </button>
              )
            })}
          </p>
        </div>
      ))}
    </div>
  )
}
