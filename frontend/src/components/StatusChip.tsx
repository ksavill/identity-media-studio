type Tone = 'gray' | 'amber' | 'green' | 'red'

const TONE_CHIP: Record<Tone, string> = {
  gray: 'border-zinc-700 bg-zinc-800/60 text-zinc-400',
  amber: 'border-amber-400/25 bg-amber-400/10 text-amber-300',
  green: 'border-emerald-400/25 bg-emerald-400/10 text-emerald-300',
  red: 'border-red-400/25 bg-red-400/10 text-red-300',
}

const TONE_DOT: Record<Tone, string> = {
  gray: 'bg-zinc-500',
  amber: 'bg-amber-400',
  green: 'bg-emerald-400',
  red: 'bg-red-400',
}

const STATUS_TONE: Record<string, Tone> = {
  // media
  uploaded: 'gray',
  ingesting: 'amber',
  ready: 'green',
  error: 'red',
  // jobs
  queued: 'amber',
  running: 'amber',
  succeeded: 'green',
  failed: 'red',
  canceled: 'gray',
  none: 'gray',
  complete: 'green',
  partial: 'amber',
  // renders
  pending: 'amber',
  // voice profiles
  enrolling: 'amber',
  disabled: 'gray',
}

const PULSING = new Set(['ingesting', 'queued', 'running', 'pending', 'enrolling'])

export function StatusChip({ status, title }: { status: string; title?: string }) {
  const tone = STATUS_TONE[status] ?? 'gray'
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium ${TONE_CHIP[tone]} ${title ? 'cursor-help' : ''}`}
    >
      <span
        className={`h-1.5 w-1.5 rounded-full ${TONE_DOT[tone]} ${PULSING.has(status) ? 'animate-pulse' : ''}`}
      />
      {status}
    </span>
  )
}
