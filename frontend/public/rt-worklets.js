// AudioWorklet processors for realtime VC (phase 7).
// Capture: buffers mic samples into fixed blocks, posts Int16 PCM to the main thread.
// Playback: pulls queued Int16 frames from the main thread and renders them out.

const BLOCK = 'block'

class CaptureProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super()
    this.blockSize = options.processorOptions.blockSize // samples at sampleRate
    this.buf = new Float32Array(this.blockSize)
    this.filled = 0
  }
  process(inputs) {
    const ch = inputs[0]?.[0]
    if (!ch) return true
    for (let i = 0; i < ch.length; i++) {
      this.buf[this.filled++] = ch[i]
      if (this.filled === this.blockSize) {
        const pcm = new Int16Array(this.blockSize)
        for (let j = 0; j < this.blockSize; j++) {
          const s = Math.max(-1, Math.min(1, this.buf[j]))
          pcm[j] = s < 0 ? s * 0x8000 : s * 0x7fff
        }
        this.port.postMessage(pcm, [pcm.buffer])
        this.filled = 0
      }
    }
    return true
  }
}

class PlaybackProcessor extends AudioWorkletProcessor {
  constructor() {
    super()
    this.queue = []
    this.cur = null
    this.pos = 0
    this.port.onmessage = (e) => {
      const pcm = e.data // Int16Array
      const f = new Float32Array(pcm.length)
      for (let i = 0; i < pcm.length; i++) f[i] = pcm[i] / 0x8000
      this.queue.push(f)
      // Drop if we fall badly behind (keeps latency bounded).
      if (this.queue.length > 24) this.queue.splice(0, this.queue.length - 24)
    }
  }
  process(_inputs, outputs) {
    const out = outputs[0][0]
    for (let i = 0; i < out.length; i++) {
      if (!this.cur || this.pos >= this.cur.length) {
        this.cur = this.queue.shift() || null
        this.pos = 0
      }
      out[i] = this.cur ? this.cur[this.pos++] : 0
    }
    return true
  }
}

registerProcessor('capture-processor', CaptureProcessor)
registerProcessor('playback-processor', PlaybackProcessor)
void BLOCK
