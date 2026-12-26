/**
 * Turns the music down while the clips make sound: ffmpeg's `sidechaincompress` with the export's settings
 * (spike/render.py: threshold 0.02, attack 20 ms, release 500 ms, everything else its default), so what you hear
 * here is what the exported film does. Input 0 is the music, input 1 the clips' own sound.
 */
const THRESHOLD = 0.02, ATTACK = 20, RELEASE = 500, KNEE = 2.82843

function hermite(x, x0, x1, p0, p1, m0, m1) {
  const width = x1 - x0, t = (x - x0) / width, t2 = t * t, t3 = t2 * t
  m0 *= width; m1 *= width
  return (2 * p0 + m0 - 2 * p1 + m1) * t3 + (-3 * p0 - 2 * m0 + 3 * p1 - m1) * t2 + m0 * t + p0
}

class Duck extends AudioWorkletProcessor {
  constructor(options) {
    super()
    this.ratio = options.processorOptions.ratio
    this.level = 0
    this.attack = Math.min(1, 1 / (ATTACK * sampleRate / 4000))
    this.release = Math.min(1, 1 / (RELEASE * sampleRate / 4000))
    this.thres = Math.log(THRESHOLD)
    const start = THRESHOLD / Math.sqrt(KNEE)
    this.quiet = start * start
    this.kneeStart = Math.log(start)
    this.kneeStop = Math.log(THRESHOLD * Math.sqrt(KNEE))
    this.kneeOut = (this.kneeStop - this.thres) / this.ratio + this.thres
  }

  gain(level) {
    const slope = Math.log(level) * 0.5
    const out = slope < this.kneeStop
      ? hermite(slope, this.kneeStart, this.kneeStop, this.kneeStart, this.kneeOut, 1, 1 / this.ratio)
      : (slope - this.thres) / this.ratio + this.thres
    return Math.exp(out - slope)
  }

  process([music, key], [out]) {
    const n = out[0].length
    for (let i = 0; i < n; i++) {
      let k = 0
      for (const c of key) k += Math.abs(c[i])
      if (key.length) k /= key.length
      k *= k
      this.level += (k - this.level) * (k > this.level ? this.attack : this.release)
      const g = this.level > this.quiet ? this.gain(this.level) : 1
      for (let c = 0; c < out.length; c++) out[c][i] = music.length ? music[c % music.length][i] * g : 0
    }
    return true
  }
}

registerProcessor('duck', Duck)
