export type ToastTone = 'ok' | 'err' | 'info'

export interface ToastMessage {
  id: number
  tone: ToastTone
  text: string
  persistent: boolean
}

type ToastListener = (toast: ToastMessage) => void

const listeners = new Set<ToastListener>()
let toastId = 0

export function showToast(tone: ToastTone, text: string, options?: { persistent?: boolean }) {
  const toast: ToastMessage = {
    id: ++toastId,
    tone,
    text,
    persistent: options?.persistent ?? tone === 'err',
  }
  listeners.forEach((listener) => listener(toast))
}

export function subscribeToToasts(listener: ToastListener): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}
