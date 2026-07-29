const clampByte = (value) => Math.max(0, Math.min(255, value))

export function analyzeScopePixels(data, width, height, pointStride = 4) {
  if (!(data instanceof Uint8ClampedArray)) {
    throw new TypeError('scope pixels must be Uint8ClampedArray')
  }
  if (!Number.isInteger(width) || width <= 0 || !Number.isInteger(height) || height <= 0) {
    throw new RangeError('scope dimensions must be positive integers')
  }
  if (data.length !== width * height * 4) {
    throw new RangeError('scope pixel length does not match dimensions')
  }
  const stride = Math.max(1, Math.round(pointStride))
  const red = Array(256).fill(0)
  const green = Array(256).fill(0)
  const blue = Array(256).fill(0)
  const waveform = []
  const vectorscope = []
  let visiblePixels = 0
  for (let pixel = 0; pixel < width * height; pixel += 1) {
    const offset = pixel * 4
    if (data[offset + 3] === 0) continue
    const r = data[offset]
    const g = data[offset + 1]
    const b = data[offset + 2]
    red[r] += 1
    green[g] += 1
    blue[b] += 1
    visiblePixels += 1
    if (pixel % stride !== 0) continue
    const y = clampByte(0.2126 * r + 0.7152 * g + 0.0722 * b)
    const cb = clampByte(128 + (b - y) * 0.5389)
    const cr = clampByte(128 + (r - y) * 0.6350)
    waveform.push({
      x: (pixel % width) / Math.max(1, width - 1),
      luma: y / 255,
    })
    vectorscope.push({
      x: cb / 255,
      y: cr / 255,
    })
  }
  return {
    histogram: { red, green, blue },
    waveform,
    vectorscope,
    visiblePixels,
  }
}
