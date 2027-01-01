import { execFileSync } from 'node:child_process'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { _electron, type ElectronApplication, expect, type Page, test } from '@playwright/test'
import { electronArgs } from './library'
import { clipAt, type Film, FPS, place } from '../src/player/film'
// @ts-expect-error plain JavaScript, shared with the command line
import { BIT, dir, make, SECONDS, songs, takes } from './make-media.mjs'

let app: ElectronApplication
let page: Page
const errors: string[] = []
const url = (file: string) => `media://local${pathToFileURL(file).pathname}`

/** The same film every time: `count` clips of `shortest` to `longest` seconds, never the same recording twice running. */
function film(count: number, shortest: number, longest: number, more: Partial<Film> = {}): Film {
  let seed = 7
  const random = () => (seed = (seed * 48271) % 2147483647) / 2147483647
  let last = -1
  const clips = [...Array(count).keys()].map((i) => {
    let n = last
    while (n === last) n = Math.floor(random() * takes.length)
    last = n
    const length = shortest + random() * (longest - shortest)
    const takeIn = random() * (SECONDS - length - 1)
    return { id: `c${i}`, url: url(takes[n].file), takeIn, takeOut: takeIn + length }
  })
  return { clips, music: [], musicLevel: 0.3, naturalLevel: 1, duck: null, ...more }
}

const takeOf = (u: string) => Number(/take(\d)/.exec(u)![1])

test.beforeAll(async () => {
  make()
  app = await _electron.launch({ args: [...electronArgs, '.'], env: { ...process.env, SIMPLECUT_TEST: '1', SIMPLECUT_PAGE: 'player', SIMPLECUT_USER_DATA: mkdtempSync(join(tmpdir(), 'simplecut-player-')), SIMPLECUT_MEDIA: dir } as Record<string, string> })
  page = await app.firstWindow()
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
  page.on('pageerror', (e) => errors.push(String(e)))
  await page.waitForFunction(() => 'player' in window)
  // Silence the speakers: the tests listen to `output` directly.
  await page.evaluate(() => {
    const p = window.player
    p.output.disconnect()
    const mute = p.context.createGain()
    mute.gain.value = 0
    p.output.connect(mute).connect(p.context.destination)
  })
})
test.afterAll(async () => { await app.close() })
test.afterEach(() => { expect(errors.splice(0)).toEqual([]) })

/** Reads the squares off the canvas: which recording, which frame. */
const reader = `(() => {
  const small = new OffscreenCanvas(${16 * BIT}, 1), c = small.getContext('2d', { willReadFrequently: true })
  const film = document.querySelector('#film')
  return () => {
    c.drawImage(film, 640 - 160, 360, ${16 * BIT}, 1, 0, 0, ${16 * BIT}, 1)
    const d = c.getImageData(0, 0, ${16 * BIT}, 1).data
    let v = 0
    for (let i = 0; i < 16; i++) if (d[(i * ${BIT} + ${BIT / 2}) * 4] > 128) v |= 1 << i
    return { take: v >> 12, frame: v & 4095 }
  }
})()`

interface Seen { t: number; take: number; frame: number; wall: number }

/** Plays from the start to the end, noting every picture shown and recording everything heard. */
async function playThrough(f: Film) {
  return page.evaluate(async ({ f, reader, tap: tapUrl }) => {
    const p = window.player
    const read = (0, eval)(reader) as () => { take: number; frame: number }
    await p.context.audioWorklet.addModule(tapUrl)
    await window.open_(f)
    await p.seek(0)
    Object.assign(p.stats, { shown: 0, skipped: 0, lateSound: 0, seekMs: [], startMs: [] })
    const tap = new AudioWorkletNode(p.context, 'tap', { numberOfOutputs: 1 })
    const heard: { at: number; x: Float32Array }[] = []
    tap.port.onmessage = (e) => heard.push(e.data)
    p.output.connect(tap)
    tap.connect(p.context.destination)
    const seen: Seen[] = []
    p.onframe = () => seen.push({ t: p.time, ...read(), wall: performance.now() })
    const memory = () => (performance as any).memory?.usedJSHeapSize / 1e6
    const before = memory()
    const ended = new Promise<void>((r) => { p.onend = r })
    await p.play()
    const startedAt = (p as any).startedAt as number
    await ended
    p.output.disconnect(tap)
    tap.disconnect()
    p.onframe = () => {}
    const rate = p.context.sampleRate
    // Blocks arrive in order and none are missing, but Chromium now and then labels two with one time: count instead.
    const labels = new Map<number, number>()
    heard.forEach((h, i) => { const first = h.at - i * 128; labels.set(first, (labels.get(first) ?? 0) + 1) })
    const first = [...labels].sort((a, b) => b[1] - a[1])[0]!
    if (first[1] < heard.length * 0.9) throw new Error('the recording has gaps')
    heard.forEach((h, i) => { h.at = first[0] + i * 128 })
    const length = Math.round(p.duration * rate)
    const pcm = new Float32Array(length)
    const zero = Math.round(startedAt * rate)
    for (const { at, x } of heard) for (let i = 0; i < x.length; i++) { const k = at + i - zero; if (k >= 0 && k < length) pcm[k] = x[i]! }
    const bytes = new Uint8Array(pcm.buffer)
    let s = ''
    for (let i = 0; i < bytes.length; i += 32768) s += String.fromCharCode(...bytes.subarray(i, i + 32768))
    return { seen, pcm: btoa(s), rate, stats: { ...p.stats }, latency: p.context.outputLatency, memory: [before, memory()] }
  }, { f, reader, tap: new URL('./tap.worklet.js', import.meta.url).href })
}

const samples = (b64: string) => { const b = Buffer.from(b64, 'base64'); return new Float32Array(b.buffer, b.byteOffset, b.length / 4) }
/** How loud one pitch is over a stretch (Goertzel): the tone's amplitude. */
function level(x: Float32Array, from: number, n: number, hz: number, rate = 48000): number {
  const w = 2 * Math.cos((2 * Math.PI * hz) / rate)
  let a = 0, b = 0
  for (let i = from; i < from + n; i++) { const s = (x[i] ?? 0) + w * a - b; b = a; a = s }
  return (2 * Math.sqrt(Math.max(0, a * a + b * b - w * a * b))) / n
}

function checkPicture(f: Film, seen: Seen[]) {
  const clips = place(f.clips)
  let wrongClip = 0, off = 0, worst = 0
  for (const s of seen) {
    const c = clipAt(clips, s.t)!
    const want = c.firstFrame + Math.floor((s.t - c.start) * FPS + 1e-3)
    // within a frame of a cut, the neighbour is still right
    const near = Math.min(s.t - c.start, c.end - s.t) < 1.5 / FPS
    if (s.take !== takeOf(c.url)) { if (!near) wrongClip++; continue }
    const d = Math.abs(s.frame - want)
    if (d > 1 && !near) off++
    if (!near) worst = Math.max(worst, d)
  }
  const gaps = seen.slice(1).map((s, i) => s.wall - seen[i]!.wall)
  const cuts = clips.slice(1).map((c) => { const i = seen.findIndex((s) => s.t >= c.start - 1 / FPS / 2); return i > 0 ? gaps[i - 1]! : 0 })
  const total = Math.round(clips.at(-1)!.end * FPS)
  const report = { pictures: seen.length, ofFrames: total, wrongClip, offByMore: off, worstFrames: worst, longestHoldMs: Math.round(Math.max(...gaps)), longestHoldAtCutMs: Math.round(Math.max(...cuts)) }
  return report
}

/** Where one clip's hum gives way to the next, against where the cut should be; and any holes in the sound. */
function checkSound(f: Film, pcm: Float32Array) {
  const clips = place(f.clips)
  const N = 480  // 10 ms
  let worstMs = 0, holes = 0
  for (const c of clips) {
    const t = takes[takeOf(c.url)]
    if (t.silent) continue
    const a = Math.round(c.start * 48000), b = Math.round(c.end * 48000)
    for (let i = a + N; i + 2 * N < b; i += N) if (level(pcm, i, N, t.tone) < 0.03) holes++
    // first moment this clip's pitch is up to half its level, in 1 ms steps
    let on = a - 2400
    while (on < a + 4800 && level(pcm, on, N, t.tone) < 0.04) on += 48
    if (c.index > 0) worstMs = Math.max(worstMs, Math.abs(on + N / 2 - a) / 48)
  }
  return { worstCutErrorMs: Math.round(worstMs * 10) / 10, holesOf10ms: holes }
}

test('sixty quick cuts: every picture and every sound where it belongs', async () => {
  const f = film(60, 1, 3)
  const r = await playThrough(f)
  const picture = checkPicture(f, r.seen)
  const sound = checkSound(f, samples(r.pcm))
  console.log({ ...picture, ...sound, ...r.stats, memoryMB: r.memory, latencyMs: r.latency * 1000 })
  expect(picture.wrongClip).toBe(0)
  expect(picture.offByMore).toBe(0)
  expect(picture.pictures).toBeGreaterThan(picture.ofFrames * 0.99)
  expect(picture.longestHoldAtCutMs).toBeLessThan(100)
  expect(sound.holesOf10ms).toBe(0)
  expect(sound.worstCutErrorMs).toBeLessThan(10)
  expect(r.stats.lateSound).toBe(0)
})

test('scrubbing shows the right frame, quickly', async () => {
  const f = film(60, 3, 12)
  const at = place(f.clips)
  const total = at.at(-1)!.end
  const times = [...Array(80).keys()].map((i) => ((i * 0.6180339) % 1) * total)
  const got = await page.evaluate(async ({ f, times, reader }) => {
    const read = (0, eval)(reader) as () => { take: number; frame: number }
    await window.open_(f)
    window.player.stats.seekMs = []
    const out = []
    for (const t of times) { await window.player.seek(t); out.push({ t, ...read() }) }
    const jumps = window.player.stats.seekMs
    // a drag: a new place every 8 ms, without waiting
    window.player.stats.seekMs = []
    const a = performance.now()
    let last: Promise<void> = Promise.resolve()
    for (let i = 0; i < 250; i++) { last = window.player.seek(20 + i / 10); await new Promise((r) => setTimeout(r, 8)) }
    await last
    while ((window.player as any).seeking) await new Promise((r) => setTimeout(r, 5))
    return { out, jumps, dragged: window.player.stats.seekMs.length, dragMs: performance.now() - a, end: read(), endAt: window.player.time }
  }, { f, times, reader })
  const want = (t: number) => { const c = clipAt(at, t)!; return { take: takeOf(c.url), frame: c.firstFrame + Math.min(c.frames - 1, Math.floor((t - c.start) * FPS + 1e-4)) } }
  for (const g of got.out) expect({ take: g.take, frame: g.frame }).toEqual(want(g.t))
  expect(got.end).toEqual(want(got.endAt))
  const ms = got.jumps.sort((a, b) => a - b)
  console.log({ seekMedianMs: ms[ms.length >> 1], seek95Ms: ms[Math.floor(ms.length * 0.95)], picturesPerSecondDragging: got.dragged / (got.dragMs / 1000) })
  expect(ms[Math.floor(ms.length * 0.95)]!).toBeLessThan(200)
})

test('pausing, jumping and playing again keeps picture and sound together', async () => {
  const f = film(30, 2, 5)
  const got = await page.evaluate(async ({ f, reader }) => {
    const p = window.player
    const read = (0, eval)(reader) as () => { take: number; frame: number }
    await window.open_(f)
    const seen: Seen[] = []
    p.onframe = () => { if (p.playing) seen.push({ t: p.time, ...read(), wall: 0 }) }
    p.stats.startMs = []; p.stats.lateSound = 0
    for (let i = 0; i < 25; i++) {
      await p.seek(((i * 0.6180339) % 1) * (p.duration - 2))
      await p.play()
      await new Promise((r) => setTimeout(r, 300))
      if (i % 3 === 0) void p.seek(p.time + 1)  // jump while playing
      await new Promise((r) => setTimeout(r, 200))
      p.pause()
    }
    p.onframe = () => {}
    return { seen, start: p.stats.startMs, late: p.stats.lateSound, nodes: (p as any).nodes.size }
  }, { f, reader })
  const picture = checkPicture(f, got.seen)
  const ms = got.start.sort((a, b) => a - b)
  console.log({ pictures: picture.pictures, wrongClip: picture.wrongClip, offByMore: picture.offByMore, playMedianMs: ms[ms.length >> 1], playWorstMs: ms.at(-1), lateSound: got.late })
  expect(picture.wrongClip).toBe(0)
  expect(picture.offByMore).toBe(0)
  expect(got.nodes).toBe(0)
  expect(ms[ms.length >> 1]!).toBeLessThan(250)
})

test('a clip at another speed shows the right frames for as long as it lasts', async () => {
  const f: Film = { ...film(3, 2, 3), clips: [
    { id: 'slow', url: url(takes[0].file), takeIn: 2, takeOut: 4, speed: 0.5 }, { id: 'fast', url: url(takes[1].file), takeIn: 10, takeOut: 14, speed: 2 }, { id: 'plain', url: url(takes[2].file), takeIn: 5, takeOut: 6 }] }
  expect(place(f.clips).map((c) => c.end - c.start)).toEqual([4, 2, 1].map((n) => expect.closeTo(n, 5)))
  const got = await page.evaluate(async ({ f, reader }) => {
    const p = window.player, read = (0, eval)(reader) as () => { take: number; frame: number }
    await window.open_(f)
    const still = []
    for (const t of [0.01, 1, 3.9, 4.5, 5.9, 6.5]) { await p.seek(t); still.push(read()) }
    const seen: Seen[] = []
    await p.seek(0)
    p.onframe = (t) => seen.push({ t, ...read(), wall: 0 })
    const ended = new Promise<void>((r) => { p.onend = r })
    await p.play(); await ended
    p.onframe = () => {}
    return { still, seen }
  }, { f, reader })
  expect(got.still).toEqual([{ take: 0, frame: 60 }, { take: 0, frame: 75 }, { take: 0, frame: 118 }, { take: 1, frame: 330 }, { take: 1, frame: 414 }, { take: 2, frame: 165 }])
  const slow = got.seen.filter((s) => s.take === 0)
  expect(slow.length).toBeGreaterThan(115)
  expect(slow.filter((s) => Math.abs(s.frame - (60 + Math.floor(s.t * 15 + 1e-3))) > 1)).toEqual([])
})

test('color, framing and words are drawn, and tried before they are saved', async () => {
  const f: Film = { ...film(1, 2, 3), clips: [
    { id: 'a', url: url(takes[0].file), takeIn: 2, takeOut: 6, look: 'swapped' }, { id: 'b', url: url(takes[3].file), takeIn: 2, takeOut: 4 },
    { id: 'c', url: url(takes[0].file), takeIn: 2, takeOut: 6, title: { url: 'words', seconds: 3 } }] }
  const got = await page.evaluate(async (f) => {
    const real = window.fetch
    window.fetch = async (at, init) => {  // tables and titles come from the engine, which this page has none of
      if (String(at) === 'words') { const c = new OffscreenCanvas(1280, 720), d = c.getContext('2d')!; d.fillStyle = '#fff'; d.fillRect(0, 0, 100, 100); return new Response(await c.convertToBlob()) }
      if (!String(at).startsWith('media://look/')) return real(at, init)
      const t = new Float32Array(33 ** 3 * 3)
      for (let b = 0, i = 0; b < 33; b++) for (let g = 0; g < 33; g++) for (let r = 0; r < 33; r++) for (const v of [b, g, r]) t[i++] = v / 32
      return new Response(t)
    }
    const p = window.player, c = document.querySelector<HTMLCanvasElement>('#film')!.getContext('2d', { willReadFrequently: true })!
    const at = (x: number, y: number) => [...c.getImageData(x, y, 1, 1).data.slice(0, 3)]
    const points = [[200, 100], [500, 600], [900, 60], [1100, 650], [30, 400]] as const, read = () => points.map(([x, y]) => at(x, y))
    await window.open_(f)
    await p.seek(1); const swapped = read()
    await p.try('a', { look: undefined, view: undefined }); const plain = read()
    await p.try('a', { look: undefined, view: { zoom: 200 } }); const zoomed = [at(640 - 80, 360 - 160), at(640 + 300, 360 + 100)]
    await p.try('a', { look: undefined, view: undefined }); const zoomedFrom = [at(640 - 40, 360 - 80), at(640 + 150, 360 + 50)]
    await p.try('a', null); const again = read()
    await p.seek(5); const tall = [40, 120, 200, 280].flatMap((x) => [60, 200, 340, 480, 620].flatMap((y) => [at(x, y), at(1279 - x, y)]))
    await p.try('b', { view: { zoom: 400 } }); const filled = [at(100, 200), at(1200, 200)]
    await p.try('b', null)
    const words = []
    for (const t of [6, 6.25, 7.5, 8.9, 9.5]) { await p.seek(t); words.push(at(50, 50)) }
    window.fetch = real
    return { swapped, plain, again, zoomed, zoomedFrom, tall, filled, words }
  }, f)
  const near = (a: number[][], b: number[][], by = 6) => a.forEach((x, i) => x.forEach((v, k) => expect(Math.abs(v - b[i]![k]!), `${i}: ${a} and ${b}`).toBeLessThanOrEqual(by)))
  near(got.swapped, got.plain.map(([r, g, b]) => [b!, g!, r!]))
  expect(got.again).toEqual(got.swapped)
  near(got.zoomed, got.zoomedFrom, 25)
const beside = got.tall.map((c) => Math.max(...c))  // a blurred copy beside it, a little darker: no black bars, nothing at its brightest
  console.log({ beside: beside.join(' ') })
  expect(beside.filter((v) => v > 8).length).toBeGreaterThan(beside.length / 2)
  expect(Math.max(...beside)).toBeLessThan(235)
  expect(got.filled.every((c) => c.some((v) => v > 20))).toBe(true)
  expect(got.words[2]).toEqual([255, 255, 255])
  expect(got.words[1]!.every((v, k) => v <= 255 && v > got.words[4]![k]! - 90)).toBe(true)
  expect(got.words[0]).not.toEqual([255, 255, 255])
  expect(got.words[4]).not.toEqual([255, 255, 255])
})

test('music plays under the clips, loops, crossfades and dips', async () => {
  // Clips: a loud one, then silence, then loud. The song changes at 14 s; the first is started 5 s before its end, so it loops.
  const loud = { id: 'a', url: url(takes[0].file), takeIn: 5, takeOut: 15 }
  const quiet = { id: 'b', url: url(takes[5].file), takeIn: 5, takeOut: 15 }
  const f: Film = {
    clips: [loud, quiet, { ...loud, id: 'c' }],
    music: [{ url: url(songs[0].file), at: 0, length: 14, offset: 40, duration: 45 }, { url: url(songs[1].file), at: 14, length: 16, offset: 3, duration: 200 }],
    musicLevel: 0.3, naturalLevel: 1, duck: 8,
  }
  const r = await playThrough(f)
  const pcm = samples(r.pcm)
  const at = (t: number, song: number) => level(pcm, Math.round(t * 48000), 4800, songs[song].tone)
  const out = { dipped: at(6, 0), full: at(12.5, 0), acrossLoop: at(4.95, 0), fadingOut: at(15, 0), fadingIn: at(15, 1), next: at(18, 1), firstGone: at(17, 0), dippedAgain: at(25, 1), late: r.stats.lateSound }
  console.log(out)
  expect(out.dipped).toBeLessThan(out.full * 0.6)
  expect(out.acrossLoop).toBeGreaterThan(out.dipped * 0.9)
  expect(out.fadingOut / out.full).toBeCloseTo(0.5, 1)
  expect(out.fadingIn / out.next).toBeCloseTo(0.5, 1)
  expect(out.firstGone).toBeLessThan(out.full * 0.02)
  expect(out.dippedAgain).toBeLessThan(out.next * 0.6)
  expect(out.late).toBe(0)
})

test('the music dips exactly as much as in the export', async () => {
  // The same two sounds through our worklet and through ffmpeg's filter, as spike/render.py runs it.
  const rate = 48000, n = rate * 6
  const music = new Float32Array(n), key = new Float32Array(n)
  for (let i = 0; i < n; i++) {
    const t = i / rate
    music[i] = 0.3 * Math.sin(2 * Math.PI * 330 * t)
    key[i] = (t % 2 < 1 ? 0.02 + 0.3 * (t / 6) : 0.001) * Math.sin(2 * Math.PI * 180 * t)
  }
  const raw = (x: Float32Array, name: string) => { writeFileSync(`${dir}${name}.f32`, Buffer.from(x.buffer)); return ['-f', 'f32le', '-ar', '48000', '-ac', '1', '-i', `${dir}${name}.f32`] }
  for (const ratio of [4, 8]) {
    const theirs = execFileSync('ffmpeg', ['-v', 'error', ...raw(music, 'duck-music'), ...raw(key, 'duck-key'), '-filter_complex',
      `[0:a][1:a]sidechaincompress=threshold=0.02:ratio=${ratio}:attack=20:release=500`, '-f', 'f32le', '-'], { maxBuffer: 1 << 26 })
    const ours = await page.evaluate(async ({ music, key, ratio, rate }) => {
      const c = new OfflineAudioContext(1, music.length, rate)
      await c.audioWorklet.addModule(window.duckWorklet)
      const node = new AudioWorkletNode(c, 'duck', { numberOfInputs: 2, outputChannelCount: [1], processorOptions: { ratio } })
      for (const [i, x] of [music, key].entries()) {
        const b = c.createBuffer(1, x.length, rate)
        b.copyToChannel(Float32Array.from(x), 0)
        const s = c.createBufferSource(); s.buffer = b; s.connect(node, 0, i); s.start()
      }
      node.connect(c.destination)
      return [...(await c.startRendering()).getChannelData(0)]
    }, { music: [...music], key: [...key], ratio, rate })
    const want = new Float32Array(theirs.buffer.slice(theirs.byteOffset, theirs.byteOffset + theirs.length))
    let worst = 0
    for (let i = 0; i < Math.min(want.length, ours.length); i++) worst = Math.max(worst, Math.abs(want[i]! - ours[i]!))
    const dip = level(want, rate * 4.5, 4800, 330) / level(want, rate * 5.6, 4800, 330)  // loud key against quiet
    console.log({ ratio, worstDifference: worst, samples: want.length, dip, oursDip: level(Float32Array.from(ours), rate * 4.5, 4800, 330) / level(Float32Array.from(ours), rate * 5.6, 4800, 330) })
    expect(dip).toBeLessThan(0.7)
    expect(want.length).toBeGreaterThan(n * 0.98)
    expect(worst).toBeLessThan(0.001)
  }
})

test('a full-length film stays in step to the end', async () => {
  test.skip(!process.env.LONG, 'eight minutes: LONG=1')
  const f = film(60, 3, 13, { music: [{ url: url(songs[1].file), at: 0, length: 900, offset: 0, duration: 200 }], duck: 8 })
  const memory = () => app.evaluate(({ app }) => Math.round(app.getAppMetrics().reduce((n, p) => n + p.memory.workingSetSize, 0) / 1024))
  const used: number[] = []
  const watch = setInterval(() => void memory().then((m) => used.push(m)), 30_000)
  const r = await playThrough(f)
  clearInterval(watch)
  const picture = checkPicture(f, r.seen)
  const sound = checkSound(f, samples(r.pcm))
  console.log({ minutes: place(f.clips).at(-1)!.end / 60, ...picture, ...sound, ...r.stats, appMemoryMB: used })
  expect(picture.wrongClip + picture.offByMore).toBe(0)
  expect(picture.pictures).toBeGreaterThan(picture.ofFrames * 0.99)
  expect(sound.holesOf10ms).toBe(0)
  expect(r.stats.lateSound).toBe(0)
})
