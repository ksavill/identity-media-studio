export interface ScopePoint {
  x: number
  y?: number
  luma?: number
}

export interface ScopeAnalysis {
  histogram: {
    red: number[]
    green: number[]
    blue: number[]
  }
  waveform: Array<{ x: number; luma: number }>
  vectorscope: Array<{ x: number; y: number }>
  visiblePixels: number
}

export function analyzeScopePixels(
  data: Uint8ClampedArray,
  width: number,
  height: number,
  pointStride?: number,
): ScopeAnalysis
