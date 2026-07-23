import { useEffect, useId, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent, ReactNode, RefObject } from 'react'
import { createPortal } from 'react-dom'

interface DialogFrameProps {
  open: boolean
  title: string
  description?: ReactNode
  children: ReactNode
  onCancel(): void
  initialFocusRef?: RefObject<HTMLElement | null>
  danger?: boolean
}

export function DialogFrame({
  open,
  title,
  description,
  children,
  onCancel,
  initialFocusRef,
  danger = false,
}: DialogFrameProps) {
  const titleId = useId()
  const descriptionId = useId()
  const panelRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const previousFocus = document.activeElement as HTMLElement | null
    const frame = window.requestAnimationFrame(() => {
      initialFocusRef?.current?.focus()
      if (!initialFocusRef?.current) {
        panelRef.current?.querySelector<HTMLElement>('button, input, select, textarea, [tabindex]:not([tabindex="-1"])')?.focus()
      }
    })
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      window.cancelAnimationFrame(frame)
      document.body.style.overflow = previousOverflow
      previousFocus?.focus()
    }
  }, [initialFocusRef, open])

  if (!open) return null

  const trapFocus = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault()
      onCancel()
      return
    }
    if (event.key !== 'Tab') return
    const focusable = [...(panelRef.current?.querySelectorAll<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [href], [tabindex]:not([tabindex="-1"])',
    ) ?? [])]
    if (focusable.length === 0) return
    const first = focusable[0]
    const last = focusable[focusable.length - 1]
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault()
      first.focus()
    }
  }

  return createPortal(
    <div
      className="dialog-backdrop fixed inset-0 z-[100] flex items-center justify-center bg-black/65 p-4 backdrop-blur-sm"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onCancel()
      }}
    >
      <div
        ref={panelRef}
        role={danger ? 'alertdialog' : 'dialog'}
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descriptionId : undefined}
        className="dialog-panel card w-full max-w-md overflow-hidden border-edge2 bg-panel shadow-2xl"
        onKeyDown={trapFocus}
      >
        <div className="border-b border-edge px-5 py-4">
          <h2 id={titleId} className="text-base font-semibold text-zinc-100">{title}</h2>
          {description ? <div id={descriptionId} className="mt-1.5 text-sm leading-relaxed text-zinc-500">{description}</div> : null}
        </div>
        {children}
      </div>
    </div>,
    document.body,
  )
}

export interface ConfirmDialogProps {
  open: boolean
  title: string
  description?: ReactNode
  confirmLabel?: string
  cancelLabel?: string
  tone?: 'default' | 'danger'
  busy?: boolean
  onConfirm(): void
  onCancel(): void
}

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  tone = 'default',
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const cancelRef = useRef<HTMLButtonElement>(null)
  return (
    <DialogFrame
      open={open}
      title={title}
      description={description}
      onCancel={busy ? () => undefined : onCancel}
      initialFocusRef={cancelRef}
      danger={tone === 'danger'}
    >
      <div className="flex justify-end gap-2 px-5 py-4">
        <button ref={cancelRef} type="button" className="btn" disabled={busy} onClick={onCancel}>{cancelLabel}</button>
        <button
          type="button"
          className={`btn ${tone === 'danger' ? 'btn-danger' : 'btn-accent'}`}
          disabled={busy}
          onClick={onConfirm}
        >
          {busy ? 'Working…' : confirmLabel}
        </button>
      </div>
    </DialogFrame>
  )
}

export interface TextPromptDialogProps {
  open: boolean
  title: string
  description?: ReactNode
  label: string
  initialValue?: string
  placeholder?: string
  confirmLabel?: string
  onConfirm(value: string): void
  onCancel(): void
}

export function TextPromptDialog({
  open,
  title,
  description,
  label,
  initialValue = '',
  placeholder,
  confirmLabel = 'Save',
  onConfirm,
  onCancel,
}: TextPromptDialogProps) {
  const [value, setValue] = useState(initialValue)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (open) setValue(initialValue)
  }, [initialValue, open])

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const next = value.trim()
    if (next) onConfirm(next)
  }

  return (
    <DialogFrame open={open} title={title} description={description} onCancel={onCancel} initialFocusRef={inputRef}>
      <form onSubmit={submit}>
        <div className="px-5 py-4">
          <label className="label" htmlFor={`${label.replace(/\s+/g, '-').toLowerCase()}-dialog-input`}>{label}</label>
          <input
            ref={inputRef}
            id={`${label.replace(/\s+/g, '-').toLowerCase()}-dialog-input`}
            className="input"
            value={value}
            placeholder={placeholder}
            onChange={(event) => setValue(event.target.value)}
            onFocus={(event) => event.currentTarget.select()}
          />
        </div>
        <div className="flex justify-end gap-2 border-t border-edge px-5 py-4">
          <button type="button" className="btn" onClick={onCancel}>Cancel</button>
          <button type="submit" className="btn btn-accent" disabled={!value.trim()}>{confirmLabel}</button>
        </div>
      </form>
    </DialogFrame>
  )
}
