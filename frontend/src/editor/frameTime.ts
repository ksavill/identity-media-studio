export function secondsToFrame(
  seconds: number,
  frameRateNum: number,
  frameRateDen: number,
): number {
  return Math.max(0, Math.round(seconds * frameRateNum / frameRateDen))
}

export function frameToSeconds(
  frame: number,
  frameRateNum: number,
  frameRateDen: number,
): number {
  return Math.max(0, frame * frameRateDen / frameRateNum)
}

export function formatFrameTimecode(
  frame: number,
  frameRateNum: number,
  frameRateDen: number,
): string {
  const nominalRate = Math.max(1, Math.round(frameRateNum / frameRateDen))
  const safeFrame = Math.max(0, Math.round(frame))
  const frames = safeFrame % nominalRate
  const totalSeconds = Math.floor(safeFrame / nominalRate)
  const seconds = totalSeconds % 60
  const minutes = Math.floor(totalSeconds / 60) % 60
  const hours = Math.floor(totalSeconds / 3600)
  return [hours, minutes, seconds, frames]
    .map((value) => String(value).padStart(2, '0'))
    .join(':')
}
