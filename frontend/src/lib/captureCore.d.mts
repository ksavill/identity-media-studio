import type { CaptureKind } from './api'

export interface CaptureSources {
  microphone: boolean
  camera: boolean
  display: boolean
  system_audio: boolean
}

export const CAPTURE_PRESETS: Readonly<Record<CaptureKind, Readonly<CaptureSources>>>

export function capturePreset(kind: CaptureKind): CaptureSources

export function captureStartBlockers(input: {
  sources: CaptureSources
}): string[]

export function selectCaptureMime(
  hasVideo: boolean,
  isSupported: (mimeType: string) => boolean,
): string

export function captureExtension(mimeType: string, hasVideo: boolean): string
