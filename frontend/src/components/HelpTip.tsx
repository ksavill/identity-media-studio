import { useEffect, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'

/**
 * Accessible inline help: a small "?" that reveals a short explanation on
 * hover, focus, or tap. Replaces load-bearing native `title=` attributes,
 * which are invisible on touch and to keyboard users. Keep content to one or
 * two sentences; link to the Help drawer for anything longer.
 */
export function HelpTip({ label = 'What is this?', children }: { label?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  const tipId = useId()
  const wrapRef = useRef<HTMLSpanElement>(null)

  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false)
    }
    const onPointerDown = (event: PointerEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) setOpen(false)
    }
    window.addEventListener('keydown', onKey)
    window.addEventListener('pointerdown', onPointerDown)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('pointerdown', onPointerDown)
    }
  }, [open])

  return (
    <span ref={wrapRef} className="relative inline-flex">
      <button
        type="button"
        className="inline-flex h-4 w-4 items-center justify-center rounded-full border border-edge2 bg-panel2 text-[10px] font-semibold text-zinc-400 hover:border-violet-400/50 hover:text-violet-300"
        aria-label={label}
        aria-expanded={open}
        aria-describedby={open ? tipId : undefined}
        onClick={() => setOpen((v) => !v)}
        onMouseEnter={() => setOpen(true)}
        onMouseLeave={() => setOpen(false)}
      >
        ?
      </button>
      {open ? (
        <span
          id={tipId}
          role="tooltip"
          className="absolute top-full left-1/2 z-50 mt-1.5 w-60 -translate-x-1/2 rounded-lg border border-edge bg-panel2 px-3 py-2 text-xs leading-relaxed font-normal text-zinc-300 normal-case shadow-lg"
        >
          {children}
        </span>
      ) : null}
    </span>
  )
}
