// Keyboard-first editing. Ignores keystrokes while typing in inputs.

import { useEffect, useRef } from 'react'

export interface KeyHandlers {
  togglePlay(): void
  undo(): void
  redo(): void
  save(): void
  split(): void
  mergeNext(): void
  addAtPlayhead(): void
  audition(): void
  deleteSelected(): void
  nudge(edge: 'start' | 'end', deltaMs: number): void
  assignLabelIndex(index: number): void
  clearSelection(): void
  zoomIn(): void
  zoomOut(): void
  zoomFit(): void
}

export function useEditorKeys(handlers: KeyHandlers) {
  const ref = useRef(handlers)
  ref.current = handlers

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return
      }
      const h = ref.current
      const mod = e.ctrlKey || e.metaKey

      if (mod && e.key.toLowerCase() === 'z' && !e.shiftKey) { e.preventDefault(); h.undo(); return }
      if (mod && (e.key.toLowerCase() === 'y' || (e.key.toLowerCase() === 'z' && e.shiftKey))) {
        e.preventDefault(); h.redo(); return
      }
      if (mod && e.key.toLowerCase() === 's') { e.preventDefault(); h.save(); return }
      if (mod) return

      switch (e.key) {
        case ' ': e.preventDefault(); h.togglePlay(); break
        case 's': case 'S': e.preventDefault(); h.split(); break
        case 'm': case 'M': e.preventDefault(); h.mergeNext(); break
        case 'a': case 'A': e.preventDefault(); h.addAtPlayhead(); break
        case 'e': case 'E': e.preventDefault(); h.audition(); break
        case 'Delete': case 'Backspace': e.preventDefault(); h.deleteSelected(); break
        case 'Escape': h.clearSelection(); break
        case '=': case '+': e.preventDefault(); h.zoomIn(); break
        case '-': case '_': e.preventDefault(); h.zoomOut(); break
        case '0': e.preventDefault(); h.zoomFit(); break
        case 'ArrowLeft':
        case 'ArrowRight': {
          e.preventDefault()
          const dir = e.key === 'ArrowRight' ? 1 : -1
          const fine = e.shiftKey ? 10 : 50
          if (e.altKey) h.nudge('end', dir * fine)
          else h.nudge('start', dir * fine)
          break
        }
        default: {
          const n = parseInt(e.key, 10)
          if (n >= 1 && n <= 9) { e.preventDefault(); h.assignLabelIndex(n - 1) }
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
}

export const KEY_HELP: Array<[string, string]> = [
  ['Space', 'play / pause'],
  ['S', 'split selected at playhead'],
  ['M', 'merge with next same-speaker'],
  ['A', 'add segment at playhead'],
  ['E', 'audition selected segment'],
  ['Del / Backspace', 'delete selected'],
  ['Esc', 'clear selection'],
  ['← / →', 'nudge start ±50ms (Shift: 10ms, Alt: end)'],
  ['1–9', 'assign speaker N to selected'],
  ['+ / − / 0', 'zoom rails in / out / fit'],
  ['Scroll over timeline', 'zoom rails at cursor'],
  ['Ctrl+Z / Y', 'undo / redo (Ctrl+Shift+Z)'],
  ['Ctrl+S', 'save revision'],
]
