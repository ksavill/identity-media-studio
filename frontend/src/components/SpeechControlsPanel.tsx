import type {
  SpeechControlCapabilities,
  SpeechControls,
} from '../lib/api'

export function SpeechControlsPanel({
  capabilities,
  value,
  onChange,
  pronunciationDetail,
}: {
  capabilities: SpeechControlCapabilities | null | undefined
  value: SpeechControls
  onChange(next: SpeechControls): void
  pronunciationDetail?: string
}) {
  const controls = capabilities?.controls ?? {}
  const pace = controls.pace
  const update = <K extends keyof SpeechControls>(
    key: K,
    next: SpeechControls[K],
  ) => onChange({ ...value, [key]: next })

  return (
    <fieldset className="rounded-md border border-edge bg-ink/30 p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <legend className="text-xs font-semibold text-zinc-300">
            Structured performance controls
          </legend>
          <div className="mt-1 text-[10px] leading-relaxed text-zinc-600">
            Native controls are deterministic request parameters. Instruction-guided
            controls steer the model and can vary between generations.
          </div>
        </div>
        <span className="rounded-full border border-edge px-2 py-1 text-[9px] text-zinc-500">
          {capabilities?.provider ?? 'provider'} · {capabilities?.model ?? 'capabilities loading'}
        </span>
      </div>

      <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <label>
          <span className="label flex items-center justify-between gap-2">
            Pace
            <ControlMode mode={pace?.mode} />
          </span>
          <input
            className="mt-2 w-full accent-violet-400"
            type="range"
            min={pace?.minimum ?? 0.25}
            max={pace?.maximum ?? 4}
            step="0.05"
            value={value.pace ?? pace?.default ?? 1}
            disabled={!pace}
            onChange={(event) => update('pace', Number(event.target.value))}
          />
          <div className="mt-1 text-center text-[10px] text-zinc-500">
            {(value.pace ?? 1).toFixed(2)}×
          </div>
        </label>
        <ControlSelect
          label="Emotion"
          capability={controls.emotion}
          value={value.emotion}
          onChange={(next) => update('emotion', next)}
        />
        <ControlSelect
          label="Style"
          capability={controls.style}
          value={value.style}
          onChange={(next) => update('style', next)}
        />
        <ControlSelect
          label="Intonation"
          capability={controls.intonation}
          value={value.intonation}
          onChange={(next) => update('intonation', next)}
        />
        <ControlSelect
          label="Tone"
          capability={controls.tone}
          value={value.tone}
          onChange={(next) => update('tone', next)}
        />
      </div>

      <div className="mt-3 rounded border border-edge/70 bg-panel/40 px-2.5 py-2 text-[10px] text-zinc-500">
        <span className="font-medium text-zinc-400">Pronunciation · Studio dictionary</span>
        {' · '}
        {pronunciationDetail ?? 'Alias substitutions are applied before synthesis; provider phoneme support is declared separately.'}
      </div>
    </fieldset>
  )
}

function ControlSelect({
  label,
  capability,
  value,
  onChange,
}: {
  label: string
  capability: SpeechControlCapabilities['controls'][string] | undefined
  value: string | null
  onChange(value: string | null): void
}) {
  return (
    <label>
      <span className="label flex items-center justify-between gap-2">
        {label}
        <ControlMode mode={capability?.mode} />
      </span>
      <select
        className="input mt-1"
        value={value ?? ''}
        disabled={!capability}
        onChange={(event) => onChange(event.target.value || null)}
      >
        <option value="">Provider default</option>
        {(capability?.options ?? []).map((option) => (
          <option key={option} value={option}>{title(option)}</option>
        ))}
      </select>
    </label>
  )
}

function ControlMode({ mode }: { mode: string | undefined }) {
  return (
    <span className={`text-[8px] uppercase tracking-wide ${
      mode === 'native' ? 'text-emerald-300' : 'text-amber-300'
    }`}>
      {mode === 'native' ? 'native' : mode === 'instruction_guided' ? 'guided' : 'off'}
    </span>
  )
}

function title(value: string) {
  return value.replaceAll('_', ' ').replace(/\b\w/g, (match) => match.toUpperCase())
}
