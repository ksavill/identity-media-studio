import { useCallback, useEffect, useRef, useState } from 'react'
import { formatFrameTimecode, frameToSeconds, secondsToFrame } from './frameTime'
import { analyzeScopePixels } from './videoScopes.mjs'

type ScopeMode = 'off' | 'histogram' | 'waveform' | 'vectorscope'

interface FrameAccurateVideoMonitorProps {
  src: string
  poster?: string
  frameRateNum: number
  frameRateDen: number
  ariaLabel: string
  adaptive?: boolean
  frame?: number
  onFrameChange?: (frame: number) => void
}

export function FrameAccurateVideoMonitor({
  src,
  poster,
  frameRateNum,
  frameRateDen,
  ariaLabel,
  adaptive = false,
  frame: controlledFrame,
  onFrameChange,
}: FrameAccurateVideoMonitorProps) {
  const videoRef = useRef<HTMLVideoElement>(null)
  const callbackId = useRef<number | null>(null)
  const sampleCanvasRef = useRef<HTMLCanvasElement>(null)
  const scopeCanvasRef = useRef<HTMLCanvasElement>(null)
  const [localFrame, setLocalFrame] = useState(controlledFrame ?? 0)
  const [durationFrames, setDurationFrames] = useState(0)
  const [actionSafe, setActionSafe] = useState(false)
  const [titleSafe, setTitleSafe] = useState(false)
  const [thirdsGuide, setThirdsGuide] = useState(false)
  const [centerGuide, setCenterGuide] = useState(false)
  const [socialGuide, setSocialGuide] = useState(false)
  const [scopeMode, setScopeMode] = useState<ScopeMode>('off')
  const [scopeError, setScopeError] = useState('')
  const currentFrame = controlledFrame ?? localFrame

  useEffect(() => {
    const video = videoRef.current
    if (!video || !adaptive) return
    let destroy = () => {}
    let canceled = false
    if (video.canPlayType('application/vnd.apple.mpegurl')) {
      video.src = src
    } else {
      void import('hls.js').then(({ default: Hls }) => {
        if (canceled || !Hls.isSupported()) return
        const hls = new Hls({
          maxBufferLength: 20,
          backBufferLength: 10,
        })
        destroy = () => hls.destroy()
        hls.loadSource(src)
        hls.attachMedia(video)
      })
    }
    return () => {
      canceled = true
      destroy()
      video.removeAttribute('src')
      video.load()
    }
  }, [adaptive, src])

  const drawScope = useCallback((video: HTMLVideoElement) => {
    if (scopeMode === 'off' || !video.videoWidth || !video.videoHeight) return
    const sample = sampleCanvasRef.current
    const output = scopeCanvasRef.current
    if (!sample || !output) return
    const sampleWidth = 192
    const sampleHeight = Math.max(
      1,
      Math.round(sampleWidth * video.videoHeight / video.videoWidth),
    )
    sample.width = sampleWidth
    sample.height = sampleHeight
    const sampleContext = sample.getContext('2d', { willReadFrequently: true })
    const context = output.getContext('2d')
    if (!sampleContext || !context) return
    try {
      sampleContext.drawImage(video, 0, 0, sampleWidth, sampleHeight)
      const pixels = sampleContext.getImageData(0, 0, sampleWidth, sampleHeight)
      const analysis = analyzeScopePixels(
        pixels.data,
        sampleWidth,
        sampleHeight,
        4,
      )
      const width = output.width
      const height = output.height
      context.fillStyle = '#050507'
      context.fillRect(0, 0, width, height)
      context.strokeStyle = 'rgba(161,161,170,0.18)'
      context.lineWidth = 1
      for (let line = 1; line < 4; line += 1) {
        const y = height * line / 4
        context.beginPath()
        context.moveTo(0, y)
        context.lineTo(width, y)
        context.stroke()
      }
      if (scopeMode === 'histogram') {
        const maximum = Math.max(
          1,
          ...analysis.histogram.red,
          ...analysis.histogram.green,
          ...analysis.histogram.blue,
        )
        const channels = [
          [analysis.histogram.red, 'rgba(248,113,113,0.8)'],
          [analysis.histogram.green, 'rgba(74,222,128,0.8)'],
          [analysis.histogram.blue, 'rgba(96,165,250,0.8)'],
        ] as const
        channels.forEach(([bins, color]) => {
          context.strokeStyle = color
          context.beginPath()
          bins.forEach((count, index) => {
            const x = index / 255 * width
            const y = height - count / maximum * (height - 4)
            if (index === 0) context.moveTo(x, y)
            else context.lineTo(x, y)
          })
          context.stroke()
        })
      } else if (scopeMode === 'waveform') {
        context.fillStyle = 'rgba(74,222,128,0.22)'
        analysis.waveform.forEach((point) => {
          context.fillRect(
            point.x * (width - 1),
            (1 - point.luma) * (height - 1),
            1,
            1,
          )
        })
      } else {
        context.strokeStyle = 'rgba(161,161,170,0.28)'
        context.beginPath()
        context.arc(width / 2, height / 2, Math.min(width, height) * 0.42, 0, Math.PI * 2)
        context.stroke()
        context.beginPath()
        context.moveTo(width / 2, 0)
        context.lineTo(width / 2, height)
        context.moveTo(0, height / 2)
        context.lineTo(width, height / 2)
        context.stroke()
        context.fillStyle = 'rgba(192,132,252,0.24)'
        analysis.vectorscope.forEach((point) => {
          context.fillRect(
            point.x * (width - 1),
            (1 - point.y) * (height - 1),
            1,
            1,
          )
        })
      }
      setScopeError('')
    } catch (error) {
      setScopeError(
        error instanceof Error ? error.message : 'Unable to sample this video frame.',
      )
    }
  }, [scopeMode])

  const reportFrame = useCallback((next: number) => {
    const bounded = Math.min(durationFrames || next, Math.max(0, Math.round(next)))
    setLocalFrame(bounded)
    onFrameChange?.(bounded)
  }, [durationFrames, onFrameChange])

  const seekFrame = useCallback((next: number) => {
    const video = videoRef.current
    if (!video) return
    const bounded = Math.min(durationFrames || next, Math.max(0, Math.round(next)))
    video.pause()
    video.currentTime = frameToSeconds(bounded, frameRateNum, frameRateDen)
    reportFrame(bounded)
  }, [durationFrames, frameRateDen, frameRateNum, reportFrame])

  useEffect(() => {
    const video = videoRef.current
    if (video && scopeMode !== 'off' && video.readyState >= 2) {
      drawScope(video)
    }
  }, [drawScope, scopeMode])

  useEffect(() => {
    const video = videoRef.current
    if (!video || controlledFrame == null || !Number.isFinite(video.duration)) return
    const actual = secondsToFrame(video.currentTime, frameRateNum, frameRateDen)
    if (Math.abs(actual - controlledFrame) > 0) {
      video.currentTime = frameToSeconds(controlledFrame, frameRateNum, frameRateDen)
    }
  }, [controlledFrame, frameRateDen, frameRateNum])

  useEffect(() => {
    const video = videoRef.current
    if (!video) return
    const sync = (_now: number, metadata: VideoFrameCallbackMetadata) => {
      reportFrame(secondsToFrame(metadata.mediaTime, frameRateNum, frameRateDen))
      drawScope(video)
      callbackId.current = video.requestVideoFrameCallback(sync)
    }
    callbackId.current = video.requestVideoFrameCallback(sync)
    return () => {
      if (callbackId.current != null) {
        video.cancelVideoFrameCallback(callbackId.current)
      }
    }
  }, [drawScope, frameRateDen, frameRateNum, reportFrame, src])

  return (
    <div
      className="space-y-2"
      tabIndex={0}
      role="group"
      aria-label={`${ariaLabel} frame controls`}
      onKeyDown={(event) => {
        if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
          event.preventDefault()
          const direction = event.key === 'ArrowLeft' ? -1 : 1
          seekFrame(currentFrame + direction * (event.shiftKey ? 10 : 1))
        } else if (event.key === 'Home') {
          event.preventDefault()
          seekFrame(0)
        } else if (event.key === 'End') {
          event.preventDefault()
          seekFrame(durationFrames)
        }
      }}
    >
      <div className="relative overflow-hidden rounded bg-black">
        <video
          ref={videoRef}
          className="aspect-video w-full"
          src={adaptive ? undefined : src}
          poster={poster}
          controls
          preload="metadata"
          aria-label={ariaLabel}
          onLoadedMetadata={(event) => {
            const duration = Number.isFinite(event.currentTarget.duration)
              ? event.currentTarget.duration
              : 0
            const frames = Math.max(
              0,
              Math.floor(duration * frameRateNum / frameRateDen),
            )
            setDurationFrames(frames)
            if (controlledFrame != null) seekFrame(controlledFrame)
          }}
          onLoadedData={(event) => drawScope(event.currentTarget)}
          onSeeked={(event) => {
            reportFrame(
              secondsToFrame(
                event.currentTarget.currentTime,
                frameRateNum,
                frameRateDen,
              ),
            )
            drawScope(event.currentTarget)
          }}
        />
        <div className="pointer-events-none absolute inset-0" aria-hidden="true">
          {actionSafe ? (
            <div className="absolute inset-[5%] border border-amber-300/70">
              <span className="absolute top-0 left-0 bg-black/60 px-1 text-[9px] text-amber-200">
                action safe
              </span>
            </div>
          ) : null}
          {titleSafe ? (
            <div className="absolute inset-[10%] border border-cyan-300/70">
              <span className="absolute right-0 bottom-0 bg-black/60 px-1 text-[9px] text-cyan-200">
                title safe
              </span>
            </div>
          ) : null}
          {thirdsGuide ? (
            <>
              <div className="absolute top-0 bottom-0 left-1/3 border-l border-white/45" />
              <div className="absolute top-0 bottom-0 left-2/3 border-l border-white/45" />
              <div className="absolute right-0 left-0 top-1/3 border-t border-white/45" />
              <div className="absolute right-0 bottom-1/3 left-0 border-t border-white/45" />
            </>
          ) : null}
          {centerGuide ? (
            <>
              <div className="absolute top-0 bottom-0 left-1/2 border-l border-fuchsia-300/60" />
              <div className="absolute right-0 left-0 top-1/2 border-t border-fuchsia-300/60" />
            </>
          ) : null}
          {socialGuide ? (
            <>
              <div className="absolute inset-y-0 left-[34.18%] w-[31.64%] border-x border-violet-300/75">
                <span className="absolute top-1 left-1 bg-black/60 px-1 text-[9px] text-violet-200">
                  9:16
                </span>
              </div>
              <div className="absolute inset-y-0 left-[21.875%] w-[56.25%] border-x border-emerald-300/60">
                <span className="absolute right-1 bottom-8 bg-black/60 px-1 text-[9px] text-emerald-200">
                  1:1
                </span>
              </div>
            </>
          ) : null}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2 rounded border border-edge bg-panel2 p-2">
        <span className="text-[10px] font-semibold uppercase tracking-wide text-zinc-500">
          Guides
        </span>
        {[
          ['Action safe', actionSafe, setActionSafe],
          ['Title safe', titleSafe, setTitleSafe],
          ['Thirds', thirdsGuide, setThirdsGuide],
          ['Center', centerGuide, setCenterGuide],
          ['9:16 / 1:1', socialGuide, setSocialGuide],
        ].map(([label, enabled, setter]) => (
          <button
            className={`rounded border px-2 py-1 text-[10px] ${
              enabled
                ? 'border-violet-300 bg-violet-400/20 text-violet-100'
                : 'border-edge bg-ink text-zinc-400'
            }`}
            key={label as string}
            type="button"
            aria-pressed={enabled as boolean}
            onClick={() => (setter as (value: boolean) => void)(!(enabled as boolean))}
          >
            {label as string}
          </button>
        ))}
        <label className="ml-auto flex items-center gap-2 text-[10px] text-zinc-500">
          Scope
          <select
            className="rounded border border-edge bg-ink px-2 py-1 text-zinc-300"
            value={scopeMode}
            onChange={(event) => setScopeMode(event.target.value as ScopeMode)}
          >
            <option value="off">Off</option>
            <option value="histogram">RGB histogram</option>
            <option value="waveform">Luma waveform</option>
            <option value="vectorscope">Vectorscope</option>
          </select>
        </label>
      </div>
      <canvas ref={sampleCanvasRef} className="hidden" aria-hidden="true" />
      {scopeMode !== 'off' ? (
        <div className="rounded border border-edge bg-black p-2">
          <canvas
            ref={scopeCanvasRef}
            className="h-36 w-full"
            width={640}
            height={180}
            role="img"
            aria-label={`${ariaLabel} ${scopeMode}`}
          />
          <div className="mt-1 flex justify-between text-[9px] uppercase tracking-wide text-zinc-600">
            <span>{scopeMode}</span>
            <span>browser-local current-frame sample</span>
          </div>
          {scopeError ? <p className="mt-1 text-[10px] text-rose-300">{scopeError}</p> : null}
        </div>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <button
          className="btn"
          type="button"
          aria-label="Step backward one frame"
          disabled={currentFrame <= 0}
          onClick={() => seekFrame(currentFrame - 1)}
        >
          −1 frame
        </button>
        <button
          className="btn"
          type="button"
          aria-label="Step forward one frame"
          disabled={durationFrames > 0 && currentFrame >= durationFrames}
          onClick={() => seekFrame(currentFrame + 1)}
        >
          +1 frame
        </button>
        <input
          className="min-w-44 flex-1 accent-violet-400"
          type="range"
          min={0}
          max={Math.max(0, durationFrames)}
          step={1}
          value={Math.min(currentFrame, durationFrames || currentFrame)}
          aria-label={`${ariaLabel} frame scrubber`}
          onChange={(event) => seekFrame(Number(event.target.value))}
        />
        <output className="min-w-36 text-right font-mono text-xs text-zinc-400">
          {formatFrameTimecode(currentFrame, frameRateNum, frameRateDen)}
          <span className="ml-2 text-zinc-600">f{currentFrame}</span>
        </output>
      </div>
      <p className="text-[10px] text-zinc-600">
        Arrow keys step one frame; Shift + Arrow steps ten. Timecode is non-drop and
        frame position uses the exact {frameRateNum}/{frameRateDen} rational rate.
      </p>
    </div>
  )
}
