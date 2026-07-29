// Portal-based dropdown menu: overlays instead of displacing layout, and is
// immune to overflow clipping (table cards use overflow-x-auto).

import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'

const MENU_GAP = 6
const MENU_VIEWPORT_PADDING = 12

export function DropdownMenu({
  label,
  children,
  className = 'btn',
  menuClassName = '',
  ariaLabel,
}: {
  label: ReactNode
  /** Render prop receives close() so items can dismiss the menu. */
  children: (close: () => void) => ReactNode
  className?: string
  menuClassName?: string
  ariaLabel?: string
}) {
  const [open, setOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState<{
    top: number
    right: number
    up: boolean
    maxHeight: number
    scroll: boolean
  }>({ top: 0, right: 0, up: false, maxHeight: 0, scroll: false })

  const close = () => {
    setOpen(false)
    triggerRef.current?.focus()
  }

  useLayoutEffect(() => {
    if (!open) return
    const rect = triggerRef.current?.getBoundingClientRect()
    const menu = menuRef.current
    if (!rect || !menu) return

    const contentHeight = menu.scrollHeight
    const roomBelow = Math.max(0, window.innerHeight - rect.bottom - MENU_GAP - MENU_VIEWPORT_PADDING)
    const roomAbove = Math.max(0, rect.top - MENU_GAP - MENU_VIEWPORT_PADDING)
    const up = contentHeight > roomBelow && roomAbove > roomBelow
    const availableHeight = Math.max(0, up ? roomAbove : roomBelow)
    setPos({
      top: up ? rect.top - MENU_GAP : rect.bottom + MENU_GAP,
      right: Math.max(MENU_VIEWPORT_PADDING, window.innerWidth - rect.right),
      up,
      maxHeight: availableHeight,
      scroll: contentHeight > availableHeight,
    })
  }, [open])

  useEffect(() => {
    if (!open) return
    const focusFrame = window.requestAnimationFrame(() => {
      menuRef.current?.querySelector<HTMLElement>('[role="menuitem"]:not([disabled])')?.focus()
    })
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node
      if (menuRef.current?.contains(target) || triggerRef.current?.contains(target)) return
      setOpen(false)
    }
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') close()
    }
    const onScroll = () => setOpen(false)
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    window.addEventListener('scroll', onScroll, true)
    window.addEventListener('resize', onScroll)
    return () => {
      window.cancelAnimationFrame(focusFrame)
      document.removeEventListener('pointerdown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('scroll', onScroll, true)
      window.removeEventListener('resize', onScroll)
    }
  }, [open])

  const moveFocus = (direction: 1 | -1) => {
    const items = [...(menuRef.current?.querySelectorAll<HTMLElement>(
      '[role="menuitem"]:not([disabled])',
    ) ?? [])]
    if (!items.length) return
    const current = items.indexOf(document.activeElement as HTMLElement)
    const next = current < 0
      ? (direction === 1 ? 0 : items.length - 1)
      : (current + direction + items.length) % items.length
    items[next].focus()
  }

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className={className}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={ariaLabel}
        onClick={() => setOpen((v) => !v)}
        onKeyDown={(event) => {
          if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault()
            setOpen(true)
          }
        }}
      >
        {label} <span aria-hidden="true" className={`transition-transform ${open ? 'rotate-180' : ''}`}>▾</span>
      </button>
      {open
        ? createPortal(
            <div
              ref={menuRef}
              role="menu"
              aria-label={ariaLabel ?? 'Actions'}
              onKeyDown={(event) => {
                if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                  event.preventDefault()
                  moveFocus(event.key === 'ArrowDown' ? 1 : -1)
                } else if (event.key === 'Home' || event.key === 'End') {
                  event.preventDefault()
                  const items = [...(menuRef.current?.querySelectorAll<HTMLElement>(
                    '[role="menuitem"]:not([disabled])',
                  ) ?? [])]
                  items[event.key === 'Home' ? 0 : items.length - 1]?.focus()
                } else if (event.key === 'Tab') {
                  setOpen(false)
                }
              }}
              className={`fixed z-[90] min-w-52 rounded-lg border border-edge bg-panel2 p-1.5 text-left shadow-xl ${menuClassName}`}
              style={{
                right: pos.right,
                maxHeight: pos.maxHeight || undefined,
                overflowY: pos.scroll ? 'auto' : 'visible',
                ...(pos.up ? { bottom: window.innerHeight - pos.top } : { top: pos.top }),
              }}
            >
              {children(close)}
            </div>,
            document.body,
          )
        : null}
    </>
  )
}

export function MenuItem({
  children,
  onClick,
  disabled = false,
  danger = false,
  title,
}: {
  children: ReactNode
  onClick(): void
  disabled?: boolean
  danger?: boolean
  title?: string
}) {
  return (
    <button
      type="button"
      role="menuitem"
      className={`flex w-full items-center justify-between gap-3 rounded-md px-2 py-1.5 text-left text-xs disabled:opacity-40 ${
        danger ? 'text-red-300 hover:bg-red-400/10' : 'text-zinc-300 hover:bg-panel hover:text-zinc-100'
      }`}
      disabled={disabled}
      title={title}
      onClick={onClick}
    >
      {children}
    </button>
  )
}

export function MenuHeading({ children }: { children: ReactNode }) {
  return <div role="presentation" className="px-2 py-1 text-[10px] font-semibold tracking-wider text-zinc-500 uppercase">{children}</div>
}

export function MenuDivider() {
  return <div role="separator" className="my-1 border-t border-edge" />
}
