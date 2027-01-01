import { ALL_FORMATS, AudioBufferSink, CanvasSink, Input, InputDisposedError, UrlSource } from 'mediabunny'
import { type Clip, clipAt, CROSSFADE, type Film, FPS, FRAMES, musicStretches, pieceFade, place, TITLE_FADE, type PlacedClip, type Stretch, titleShows, linesOf } from './film'
import { Painter } from './picture'
import duckWorklet from './duck.worklet.js?url'

/**
 * Plays a plan as a film, straight from the recordings' proxies: nothing is rendered first, so an edit is heard and
 * seen at once. Mediabunny reads and decodes the files; this decides what plays when. The audio clock leads and the
 * picture follows it, so the two can't drift apart.
 */

/** Frames decoded ahead of the picture, and seconds of sound ahead of the ear. */
const FRAMES_AHEAD = 12
const SOUND_AHEAD = 1.5
/** The next clip's decoder opens this long before its cut. */
const CLIP_AHEAD = 2.5

type Picture = HTMLCanvasElement | OffscreenCanvas
interface Frame { at: number; canvas: Picture; clip: PlacedClip }
/** The film changed, or its page closed, while a frame was on its way: there's nothing to show. */
const closed = (e: unknown): null => { if (e instanceof InputDisposedError) return null; throw e }

/** What a slider being dragged does to a clip before it's saved. */
export type Trial = Pick<Clip, 'look' | 'view'>
interface Source { input: Input; video: Promise<CanvasSink | null>; still: Promise<CanvasSink | null>; sound: Promise<AudioBufferSink | null> }
type Frames = AsyncGenerator<{ canvas: Picture; k: number }, void, unknown>

export interface PlayerStats { shown: number; skipped: number; lateSound: number; seekMs: number[]; startMs: number[] }

export class FilmPlayer {
  readonly context = new AudioContext({ sampleRate: 48000, latencyHint: 'interactive' })
  readonly stats: PlayerStats = { shown: 0, skipped: 0, lateSound: 0, seekMs: [], startMs: [] }
  /** Everything the film sounds like, before the speakers. */
  readonly output = this.context.createGain()
  onframe: (t: number) => void = () => {}
  onend: () => void = () => {}

  playing = false
  clips: PlacedClip[] = []
  duration = 0

  private readonly draw: CanvasRenderingContext2D
  /** The film's frame. */
  private width = 1280
  private height = 720
  private readonly painter = new Painter(this.width, this.height)
  private last: Frame | null = null
  private trial: { clip: string; does: Trial } | null = null
  private readonly titles = new Map<string, Promise<Words | null>>()
  private readonly words = new Map<string, Words>()
  private readonly natural = this.context.createGain()
  private readonly music = this.context.createGain()
  private readonly naturalLevel = this.context.createGain()
  private duck: AudioWorkletNode | null = null
  private ready: Promise<void>
  private film: Film | null = null
  private songs: Stretch[] = []
  private readonly sources = new Map<string, Source>()
  /** Bumped by every play, pause and seek: older async work sees it changed and stops. */
  private run = 0
  private position = 0
  private startedAt = 0
  private queue: Frame[] = []
  private readonly nodes = new Set<AudioBufferSourceNode>()
  private wanted: number | null = null
  private seeking = false
  private ticking = 0
  private skimming: object | null = null
  private peeked: { url: string; t: number; clip?: string } | null = null
  private peeking = false
  /** 1 while playing with sound, more while running ahead without it. */
  rate = 1

  constructor(private readonly canvas: HTMLCanvasElement) {
    canvas.width = this.width
    canvas.height = this.height
    this.draw = canvas.getContext('2d', { alpha: false, desynchronized: false })!
    this.natural.connect(this.naturalLevel).connect(this.output)
    this.output.connect(this.context.destination)
    this.ready = this.context.audioWorklet.addModule(duckWorklet)
    this.ready.catch(() => {})  // left before the sound was set up; load() still hears of a failure
    const tick = () => { this.tick(); this.ticking = requestAnimationFrame(tick) }
    this.ticking = requestAnimationFrame(tick)
  }

  /** Show another film, or the same one after an edit; keeps the place. */
  async load(film: Film): Promise<void> {
    await this.ready
    const again = this.playing
    this.pause()
    this.film = film
    this.trial = null
    this.shape(...FRAMES[film.aspect ?? 'wide'])
    this.clips = place(film.clips)
    this.duration = this.clips.at(-1)?.end ?? 0
    this.songs = musicStretches(film.music, this.duration)
    this.naturalLevel.gain.value = film.naturalLevel
    this.music.disconnect()
    this.duck?.disconnect()
    if (this.duck) this.natural.disconnect(this.duck)
    this.duck = null
    if (film.duck) {
      this.duck = new AudioWorkletNode(this.context, 'duck', { numberOfInputs: 2, outputChannelCount: [2], processorOptions: { ratio: film.duck } })
      this.music.connect(this.duck, 0, 0)
      this.natural.connect(this.duck, 0, 1)
      this.duck.connect(this.output)
    } else {
      this.music.connect(this.output)
    }
    const used = new Set([...this.clips, ...this.songs].map((c) => c.url))
    for (const [url, s] of this.sources) if (!used.has(url)) { s.input.dispose(); this.sources.delete(url) }
    this.position = Math.min(this.position, this.duration)
    await this.seek(this.position)
    if (again) await this.play()
  }

  private shape(width: number, height: number): void {
    if (width === this.width && height === this.height) return
    this.canvas.width = this.width = width
    this.canvas.height = this.height = height
    this.painter.size(width, height)
    this.last = null
    for (const s of this.sources.values()) s.input.dispose()  // they decode for the old frame
    this.sources.clear()
  }

  /** Where the film is now, as heard. */
  get time(): number {
    if (!this.playing) return this.position
    return Math.min(this.duration, Math.max(this.position, this.context.currentTime - this.context.outputLatency - this.startedAt))
  }

  async play(): Promise<void> {
    this.skimming = null
    if (this.playing || !this.clips.length) return
    const asked = performance.now()
    const run = ++this.run
    if (this.position >= this.duration - 1 / FPS) this.position = 0
    await this.context.resume()
    const from = this.position
    // One pump for the picture, one for the clips' sound, one per song (they overlap while crossfading).
    const natural = this.clips.filter((c) => (c.speed ?? 1) === 1).map((c) => ({ url: c.url, at: c.start, from: c.takeIn, length: c.end - c.start }))
    const pumps = [this.pumpFrames(from, run), this.pumpSound(natural, from, run),
      ...this.film!.music.map((_, i) => this.pumpSound(this.songs.filter((s) => s.piece === i), from, run))]
    await Promise.all(pumps.map((p) => p.next()))  // the first picture and sounds are ready before the clock starts
    if (run !== this.run) { for (const p of pumps) void p.return(undefined); return }
    this.startedAt = this.context.currentTime + 0.05 - from
    this.playing = true
    this.rate = 1
    this.stats.startMs.push(performance.now() - asked)
    for (const p of pumps) void this.drain(p)
  }

  pause(): void {
    this.skimming = null
    this.position = this.time
    this.stop()
  }

  /** Playing, or running ahead. */
  get moving(): boolean { return this.playing || this.skimming !== null }

  /** Run ahead without sound, `rate` times as fast, showing the frames there's time to decode. */
  skim(rate: number): void {
    this.pause()
    this.rate = rate
    const mine = this.skimming = {}, from = this.position, began = performance.now()
    const go = () => {
      if (this.skimming !== mine) return
      const t = from + (performance.now() - began) / 1000 * rate
      void this.look(t)
      if (t < this.duration) requestAnimationFrame(go)
      else { this.skimming = null; this.onend() }
    }
    go()
  }

  /** Show one frame of a recording without moving in the film, while a clip's edge is dragged. Null shows the film again. */
  async peek(url: string | null, t = 0, clip?: string): Promise<void> {
    if (url === null) { this.peeked = null; await this.look(this.position); return }
    if (this.moving) this.pause()
    this.peeked = { url, t, clip }
    if (this.peeking) return
    this.peeking = true
    try {
      while (this.peeked) {
        const now: { url: string; t: number; clip?: string } = this.peeked
        const got = await this.source(now.url).still.then((s) => s?.getCanvas(now.t)).catch(closed)
        const clip = this.clips.find((c) => c.id === now.clip && !c.opening)
        if (got && this.peeked) this.picture(got.canvas, clip, now.t)
        if (this.peeked === now) break
      }
    } finally {
      this.peeking = false
    }
  }

  /** How much to zoom so a clip covers the whole frame, once one of its pictures has shown. */
  covers(clip: string): number | null {
    const c = this.last?.clip.id === clip && !this.last.clip.opening ? this.last.canvas : null
    const w = c && this.width / c.width, h = c && this.height / c.height
    return w && h && Math.ceil(Math.max(w, h) / Math.min(w, h) * 100)
  }

  /** See a color or a framing on a clip before it's saved; null shows the clip as it is. */
  async try(clip: string, does: Trial | null): Promise<void> {
    this.trial = does && { clip, does }
    await this.painter.ready(does?.look)
    if (!this.moving && !this.peeked && this.last && (!does || this.trial?.does === does)) this.paint(this.last)
  }

  /** Go to a film time and show its frame. While dragging, only the latest place asked for is decoded. */
  async seek(t: number): Promise<void> {
    this.skimming = null
    await this.look(t)
  }

  private async look(t: number): Promise<void> {
    const again = this.playing
    this.stop()
    this.position = Math.max(0, Math.min(t, this.duration))
    this.wanted = this.position
    if (this.seeking) return
    this.seeking = true
    try {
      while (this.wanted !== null) {
        const at = this.wanted
        this.wanted = null
        const asked = performance.now()
        const frame = await this.frame(at).catch(closed)
        if (frame && !this.playing) this.show(frame)
        this.stats.seekMs.push(performance.now() - asked)
      }
    } finally {
      this.seeking = false
    }
    if (again) await this.play()
  }

  async destroy(): Promise<void> {
    cancelAnimationFrame(this.ticking)
    this.skimming = null
    this.stop()
    for (const s of this.sources.values()) s.input.dispose()
    this.sources.clear()
    this.painter.destroy()
    await this.context.close()
  }

  // MARK: picture

  private tick(): void {
    if (!this.playing) return
    const t = this.time
    let next: Frame | undefined
    let passed = 0
    while (this.queue[0] && this.queue[0].at <= t + 1e-4) { next = this.queue.shift(); passed++ }
    if (next) {
      this.stats.skipped += passed - 1
      this.show(next)
    }
    if (t >= this.duration) {
      this.position = this.duration
      this.stop()
      this.onend()
    }
  }

  private show(f: Frame): void {
    this.paint(f)
    this.stats.shown++
    this.onframe(f.at)
  }

  private paint(f: Frame): void {
    this.last = f
    this.picture(f.canvas, f.clip, f.clip.takeIn + (f.at - f.clip.start) * (f.clip.speed ?? 1))
    const { title, start, end } = f.clip, words = title && this.words.get(title.url)
    if (!words) return
    const t = f.at - start, shows = titleShows(title, end - start, t), leaving = titleShows(title, end - start, Math.max(TITLE_FADE, t))
    for (const l of words.cuts.length ? linesOf(words.cuts, this.height, t) : [{ top: 0, height: this.height, y: 0, alpha: shows }]) {
      this.draw.globalAlpha = Math.min(l.alpha, leaving)
      this.draw.drawImage(words.picture, 0, l.top, this.width, l.height, 0, l.y, this.width, l.height)
    }
    this.draw.globalAlpha = 1
  }

  private picture(canvas: Picture, clip: PlacedClip | undefined, t: number): void {
    const does = clip?.opening ? undefined : clip && this.trial?.clip === clip.id ? { ...clip, ...this.trial.does } : clip
    const painted = this.painter.paint(canvas, does?.look, does?.view, t)
    if (painted) { this.draw.drawImage(painted, 0, 0); return }
    const fit = Math.min(this.width / canvas.width, this.height / canvas.height), w = Math.round(canvas.width * fit), h = Math.round(canvas.height * fit)
    if (w < this.width || h < this.height) { this.draw.fillStyle = '#000'; this.draw.fillRect(0, 0, this.width, this.height) }
    this.draw.drawImage(canvas, (this.width - w) / 2, (this.height - h) / 2, w, h)
  }

  /** A clip's color table and its words, before they're due. */
  private async prepare(clip: PlacedClip): Promise<void> {
    const url = clip.title?.url
    if (url && !this.titles.has(url)) {
      this.titles.set(url, wordsFrom(url).catch(() => null))
      if (this.titles.size > 40) { const [old] = this.titles.keys(); this.titles.delete(old!); this.words.get(old!)?.picture.close(); this.words.delete(old!) }
    }
    const [words] = await Promise.all([url && this.titles.get(url), this.painter.ready(clip.look)])
    if (url && words) this.words.set(url, words)
  }

  private async frame(t: number): Promise<Frame | null> {
    const clip = clipAt(this.clips, t)
    if (!clip) return null
    const sink = await this.source(clip.url).still
    const k = Math.min(clip.frames - 1, Math.floor((t - clip.start) * FPS + 1e-4))
    const [got] = await Promise.all([sink?.getCanvas(sourceTime(clip, k)), this.prepare(clip)])
    return got ? { at: clip.start + k / FPS, canvas: got.canvas, clip } : null
  }

  private async drain(pump: AsyncGenerator<void>): Promise<void> {
    for await (const _ of pump);
  }

  /** Decodes into the queue, one clip after another, opening each clip's decoder before the cut needs it. */
  private async *pumpFrames(from: number, run: number): AsyncGenerator<void> {
    const start = clipAt(this.clips, from)!
    let next: Promise<Opened> | null = null
    try {
      for (let i = start.index; i < this.clips.length; i++) {
        const clip = this.clips[i]!
        const skip = i === start.index ? Math.floor((from - clip.start) * FPS + 1e-4) : 0
        const { frames, first } = await (next ?? this.open(clip, skip))
        next = null
        for (let f = first; !f.done; f = await frames.next()) {
          const at = clip.start + f.value.k / FPS
          if (at >= clip.end - 1e-6) break
          this.queue.push({ at, canvas: f.value.canvas, clip })
          yield
          while (this.queue.length >= FRAMES_AHEAD && run === this.run) await sleep(8)
          if (run !== this.run) { await frames.return(); return }
          const after = this.clips[i + 1]
          if (after && !next && clip.end - this.time < CLIP_AHEAD) next = this.open(after, 0)
        }
        await frames.return()
      }
    } finally {
      void next?.then((o) => o.frames.return())
    }
  }

  private async open(clip: PlacedClip, skip: number): Promise<Opened> {
    const sink = await this.source(clip.url).video
    const frames: Frames = sink ? framesOf(sink, clip, skip) : (async function* () {})()
    const [first] = await Promise.all([frames.next(), this.prepare(clip)])
    return { frames, first }
  }

  // MARK: sound

  /**
   * Schedules stretches of files against the audio clock, a little ahead, cut to the sample at both ends. Yields once,
   * when its first sound is decoded (or none is due yet), and schedules nothing until asked to go on.
   */
  private async *pumpSound(stretches: Stretch[], from: number, run: number): AsyncGenerator<void> {
    let primed = false
    const clock = () => primed ? this.context.currentTime - this.startedAt : from
    for (const s of stretches) {
      const end = s.at + s.length
      if (end <= from) continue
      if (s.at - clock() > CLIP_AHEAD) {
        if (!primed) { yield; primed = true }
        while (s.at - clock() > CLIP_AHEAD) { await sleep(50); if (run !== this.run) return }
      }
      const sink = await this.source(s.url).sound
      if (run !== this.run) return
      if (!sink) continue
      const begin = s.from + Math.max(0, from - s.at)
      for await (const { buffer, timestamp } of sink.buffers(begin, s.from + s.length)) {
        if (!primed) { yield; primed = true }
        if (run !== this.run) return
        const into = s.piece === undefined ? this.natural : this.pieceBus(s.piece, Math.max(from, s.at))
        const head = Math.max(0, begin - timestamp)
        const tail = Math.min(buffer.duration, s.from + s.length - timestamp)
        if (tail > head) this.schedule(buffer, s.at + timestamp + head - s.from, head, tail - head, into)
        while (s.at + timestamp - s.from - clock() > SOUND_AHEAD) { await sleep(50); if (run !== this.run) return }
      }
    }
  }

  private schedule(buffer: AudioBuffer, at: number, offset: number, length: number, into: AudioNode): void {
    const rate = this.context.sampleRate
    let when = Math.round((this.startedAt + at) * rate) / rate
    const late = this.context.currentTime - when
    if (late > 0) {  // the machine fell behind: keep in step, lose the part that's gone
      this.stats.lateSound++
      when += late; offset += late; length -= late
      if (length <= 0) return
    }
    const node = this.context.createBufferSource()
    node.buffer = buffer
    node.connect(into)
    node.start(when, offset, length)
    this.nodes.add(node)
    node.onended = () => { this.nodes.delete(node); node.disconnect() }
  }

  private buses = new Map<number, GainNode>()

  /** One gain per song, following its crossfades from wherever playing starts. */
  private pieceBus(piece: number, from: number): GainNode {
    const have = this.buses.get(piece)
    if (have) return have
    const film = this.film!
    const p = film.music[piece]!
    const g = this.context.createGain()
    const level = (t: number) => film.musicLevel * pieceFade(film.music, piece, t, this.duration)
    const on = (t: number) => Math.max(this.context.currentTime, this.startedAt + t)
    g.gain.setValueAtTime(level(from), on(from))
    for (const t of [p.at, p.at + CROSSFADE, p.at + p.length, p.at + p.length + CROSSFADE].filter((t) => t > from).sort((a, b) => a - b)) {
      g.gain.linearRampToValueAtTime(level(t), on(t))
    }
    g.connect(this.music)
    this.buses.set(piece, g)
    return g
  }

  // MARK: shared

  private stop(): void {
    this.run++
    this.playing = false
    this.queue = []
    for (const n of this.nodes) { n.onended = null; n.stop(); n.disconnect() }
    this.nodes.clear()
    for (const g of this.buses.values()) g.disconnect()
    this.buses.clear()
  }

  private source(url: string): Source {
    const have = this.sources.get(url)
    if (have) return have
    const input = new Input({ source: new UrlSource(url, { maxCacheSize: 16 << 20 }), formats: ALL_FORMATS })
    const video = input.getPrimaryVideoTrack()
    const sink = (poolSize: number) => video.then(async (t) => t && await t.canDecode()
      ? new CanvasSink(t, { ...covering(t.displayWidth, t.displayHeight, this.width, this.height), fit: 'fill', poolSize }) : null).catch(closed)  // closed before anything asked for it
    const s: Source = {
      input,
      video: sink(FRAMES_AHEAD + 4),
      still: sink(2),
      sound: input.getPrimaryAudioTrack().then(async (t) => t && await t.canDecode() ? new AudioBufferSink(t) : null).catch(closed),
    }
    this.sources.set(url, s)
    return s
  }
}

/** A title's picture, and where it comes apart into lines. */
interface Words { picture: ImageBitmap; cuts: number[] }
async function wordsFrom(url: string): Promise<Words | null> {
  const r = await fetch(url)
  return r.ok ? { picture: await createImageBitmap(await r.blob()), cuts: (r.headers.get('x-lines') || '').split(',').filter(Boolean).map(Number) } : null
}

interface Opened { frames: Frames; first: IteratorResult<{ canvas: Picture; k: number }, void> }

/** The picture as large as it covers the film's frame, and no larger than it is. */
function covering(w: number, h: number, W: number, H: number): { width: number; height: number } {
  const s = Math.min(1, Math.max(W / w, H / h))
  return { width: Math.round(w * s), height: Math.round(h * s) }
}

/** Where in the recording a clip's k-th frame is. */
const sourceTime = (clip: PlacedClip, k: number) => (clip.firstFrame + Math.floor(k * (clip.speed ?? 1) + 1e-6) + 0.5) / FPS

async function* framesOf(sink: CanvasSink, clip: PlacedClip, skip: number): Frames {
  if ((clip.speed ?? 1) === 1) {
    for await (const { canvas, timestamp } of sink.canvases(sourceTime(clip, skip), (clip.firstFrame + clip.frames) / FPS)) yield { canvas, k: Math.round(timestamp * FPS - clip.firstFrame) }
    return
  }
  let k = skip
  const times = function* () { for (let i = skip; i < clip.frames; i++) yield sourceTime(clip, i) }
  for await (const got of sink.canvasesAtTimestamps(times())) { if (got) yield { canvas: got.canvas, k }; k++ }
}

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))
