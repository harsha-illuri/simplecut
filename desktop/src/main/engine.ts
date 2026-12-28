import { type ChildProcess, spawn } from 'node:child_process'
import { existsSync, mkdirSync, openSync, readFileSync, rmSync } from 'node:fs'
import { homedir } from 'node:os'
import { delimiter, join } from 'node:path'
import type { Job } from '../shared/types'
import { config, inside } from './config'

/** Finds the engine that already runs for this library, or starts one, and talks to its local API. The token stays in
 * this process: windows ask through here. */

export type EngineState = { phase: 'connecting' } | { phase: 'connected' } | { phase: 'failed'; message: string }
export interface Reply { status: number; data: unknown }

const windows = process.platform === 'win32'
const utf8 = windows ? { PYTHONUTF8: '1' } : {}  // its log, whatever language Windows is in
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

/** The app's own ffmpeg first, then programs this computer keeps outside the path an app gets. */
export const toolPath = [...(inside() ? [join(inside(), 'bin')] : [join(import.meta.dirname, '../../vendor/ffmpeg')]), ...(windows ? [] : ['/opt/homebrew/bin', '/usr/local/bin']), process.env.PATH ?? ''].join(delimiter)

export class Engine {
  state: EngineState = { phase: 'connecting' }
  active: Job[] = []
  onState: (s: EngineState) => void = () => {}
  onJobs: (active: Job[]) => void = () => {}
  onFinished: (job: Job) => void = () => {}
  /** Every file the engine names: what windows may show. */
  onFile: (path: string) => void = () => {}

  private base = ''
  private token = ''
  private child: ChildProcess | null = null
  private run = 0
  private stream: AbortController | null = null

  async start(): Promise<void> {
    const run = ++this.run
    this.set({ phase: 'connecting' })
    try {
      if (!await this.find()) {
        this.launch()
        const deadline = Date.now() + 60_000
        while (!await this.find()) {
          if (run !== this.run) return
          if (this.child?.exitCode != null) throw new Error(`Part of SimpleCut stopped while starting (code ${this.child.exitCode}).`)
          if (Date.now() > deadline) throw new Error('SimpleCut took too long to start.')
          await sleep(300)
        }
      }
      if (run !== this.run) return
      this.set({ phase: 'connected' })
      void this.watch(run)
    } catch (e) {
      if (run === this.run) this.set({ phase: 'failed', message: (e as Error).message })
    }
  }

  /** Stop the engine if this app started it; one started elsewhere keeps running. */
  async stop(): Promise<void> {
    this.run++
    this.stream?.abort()
    const child = this.child
    this.child = null
    if (!child || child.exitCode !== null) return
    const gone = new Promise((r) => child.once('exit', r))
    child.kill()
    if (await Promise.race([gone.then(() => true), sleep(5000)]) !== true) child.kill('SIGKILL')
  }

  async restart(): Promise<void> {
    await this.stop()
    this.active = []
    this.onJobs([])
    await this.start()
  }

  async request(method: string, path: string, body?: unknown): Promise<Reply> {
    let res: Response
    try {
      res = await this.fetch(method, path, body ?? (method === 'POST' ? {} : undefined))  // a job with only its defaults still wants a body
    } catch {
      return { status: 0, data: { detail: "Part of SimpleCut isn't running. Try again in a moment." } }
    }
    const text = await res.text()
    try {
      const data: unknown = JSON.parse(text, (key, value: unknown) => {
        if ((key === 'proxy' || key === 'path' || key === 'saved' || key === 'face') && typeof value === 'string') this.onFile(value)
        return value
      })
      return { status: res.status, data }
    } catch {
      return { status: res.status, data: null }
    }
  }

  async get<T>(path: string): Promise<T | null> {
    const r = await this.request('GET', path)
    return r.status === 200 ? r.data as T : null
  }

  /** Something that isn't JSON: a song's cover, a color table, a title. */
  picture(path: string): Promise<Response> { return this.fetch('GET', path) }

  private fetch(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
    if (!this.base || /^\/|\.\.|:\/\//.test(path)) return Promise.reject(new Error('Not an engine address'))
    return fetch(`${this.base}/${path}`, {
      method, signal, headers: { 'X-SimpleCut-Token': this.token, ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  }

  private set(s: EngineState): void {
    this.state = s
    this.onState(s)
  }

  private async find(): Promise<boolean> {
    try {
      const { port, token } = JSON.parse(readFileSync(join(config().library, 'engine.json'), 'utf8')) as { port: number; token: string }
      this.base = `http://127.0.0.1:${port}`
      this.token = token
      return (await this.fetch('GET', 'health')).ok
    } catch {
      return false
    }
  }

  private launch(): void {
    const { engineDir, library, port, endpoint } = config()
    if (!engineDir) throw new Error("SimpleCut can't find its own files. Choose their folder in Settings.")
    const args = ['-m', 'engine', '--library', library, ...(endpoint ? ['--endpoint', endpoint] : []), 'serve', '--port', String(port), '--exit-with', String(process.pid)]
    // The app's own Python; in the repo its virtual environment's, so stop signals reach the engine directly; uv otherwise.
    const own = engineDir === inside()
    const python = join(engineDir, own ? windows ? 'python/python.exe' : 'python/bin/python3.12' : windows ? '.venv/Scripts/python.exe' : '.venv/bin/python')
    const uv = [join(homedir(), '.local/bin/uv'), '/opt/homebrew/bin/uv', '/usr/local/bin/uv', join(homedir(), '.cargo/bin/uv')].map((p) => windows ? `${p}.exe` : p).find(existsSync)
    if (!existsSync(python) && !uv) throw new Error('SimpleCut needs a free tool called uv, which is not on this computer.')
    mkdirSync(library, { recursive: true })
    rmSync(join(library, 'engine.json'), { force: true })  // a stale file from an engine that died
    const log = openSync(join(library, 'engine.log'), 'w')
    const [program, all] = existsSync(python) ? [python, args] : [uv!, ['run', 'python', ...args]]
    const child = spawn(program, all, { cwd: engineDir, env: own ? { ...process.env, ...utf8, PATH: toolPath, PYTHONNOUSERSITE: '1', PYTHONDONTWRITEBYTECODE: '1', PYTHONPATH: undefined, PYTHONHOME: undefined } : { ...process.env, ...utf8, PATH: toolPath }, stdio: ['ignore', log, log], windowsHide: true })
    child.on('error', () => {})
    child.on('exit', () => {
      if (this.child !== child || this.state.phase !== 'connected') return
      this.run++
      this.set({ phase: 'failed', message: 'Part of SimpleCut stopped. Its log is in the library folder.' })
    })
    this.child = child
  }

  /** Follow the active jobs (server-sent events), and fetch each one's last state when it leaves the list. */
  private async watch(run: number): Promise<void> {
    while (run === this.run) {
      try {
        this.stream = new AbortController()
        const res = await this.fetch('GET', 'jobs/stream', undefined, this.stream.signal)
        let rest = ''
        for await (const chunk of res.body!.pipeThrough(new TextDecoderStream())) {
          const lines = (rest + chunk).split('\n')
          rest = lines.pop()!
          for (const line of lines) if (line.startsWith('data: ') && run === this.run) await this.apply(JSON.parse(line.slice(6)) as Job[])
        }
      } catch { /* dropped: reconnect */ }
      await sleep(2000)
    }
  }

  private async apply(active: Job[]): Promise<void> {
    const gone = this.active.filter((j) => !active.some((a) => a.id === j.id))
    this.active = active
    this.onJobs(active)
    for (const j of gone) {
      const last = await this.get<Job>(`jobs/${j.id}`)
      if (last) this.onFinished(last)
    }
  }
}
