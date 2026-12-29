import { QueryCache, QueryClient, useQuery } from '@tanstack/react-query'
import type { EngineState } from '../../main/engine'
import type { Reply } from '../../main/engine'
import { isActive } from '../../shared/jobs'
import type { LocalApp, AppSettings, EventSummary, FootageEvent, Job, MachineList, Person, Project, Track } from '../../shared/types'
import { signal } from './signal'

/**
 * The engine's data. Each address is a query, so every view that shows it stays the same; a change asks for all of
 * them again, and jobs that move ask for what they move.
 */

export class EngineError extends Error {
  constructor(readonly status: number, message: string) { super(message) }
}

const words = (r: Reply): string => {
  const d = (r.data as { detail?: unknown } | null)?.detail
  return typeof d === 'string' ? d : Array.isArray(d) ? d.map((x: { msg?: string }) => x.msg).filter(Boolean).join('. ') : `That didn't work (error ${r.status}). Try again.`
}

export async function ask<T>(method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown): Promise<T> {
  const r = await window.desktop.request(method, path, body)
  if (r.status < 200 || r.status > 299) throw new EngineError(r.status, words(r))
  return r.data as T
}

// MARK: what went wrong

export const toast = signal<string | null>(null)
export const say = (message: string): void => toast.set(message.slice(0, 1).toUpperCase() + message.slice(1))

export const queries = new QueryClient({
  queryCache: new QueryCache({ onError: (e, q) => { if (!q.meta?.quiet && engine.get().phase === 'connected' && !(e instanceof EngineError && e.status === 404)) say(e.message) } }),
  defaultOptions: { queries: { retry: false, staleTime: Infinity, gcTime: 600_000, refetchOnWindowFocus: false, refetchOnReconnect: false, networkMode: 'always' } },
})

interface How { /** Say nothing when it fails: the view does. */ quiet?: boolean; /** Not asked for again when something changes: it costs a search, or knocks on a machine. */ slow?: boolean; every?: number }
export function useApi<T>(path: string | null, how: How = {}) {
  return useQuery<T>({
    queryKey: [how.slow ? 'slow' : 'live', path], enabled: path !== null, queryFn: () => ask<T>('GET', path!), meta: { quiet: how.quiet },
    refetchInterval: how.every, refetchOnMount: how.slow ? false : true,
  })
}
/** Just the answer, or undefined until there is one. */
export const useData = <T>(path: string | null, how?: How): T | undefined => useApi<T>(path, how).data

export const refresh = (match?: (path: string) => boolean): Promise<void> =>
  queries.invalidateQueries({ predicate: (q) => q.queryKey[0] === 'live' && (!match || match(String(q.queryKey[1]))) })
export const refreshSlow = (start: string): Promise<void> => queries.invalidateQueries({ predicate: (q) => q.queryKey[0] === 'slow' && String(q.queryKey[1]).startsWith(start) })

/** Put an answer the engine just gave where the views read it. */
export const know = <T>(path: string, data: T): void => { queries.setQueryData(['live', path], data) }

/** Do something, then ask for everything on screen again. When the engine refuses, its words show and this is
 * null. `touches` names what to ask for at once; the rest is asked for when it's next shown. */
export async function act<T = unknown>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown, touches?: (path: string) => boolean): Promise<{ data: T } | null> {
  try {
    const data = await ask<T>(method, path, body)
    if (data && typeof data === 'object' && 'stages' in data) startWatching(data as unknown as Job)
    if (touches) await queries.invalidateQueries({ predicate: (q) => q.queryKey[0] === 'live', refetchType: 'none' })
    await refresh(touches)
    if (/^machines|^settings/.test(path)) void refreshSlow('machines')
    if (path.startsWith('music/online') || path === 'settings') void refreshSlow('music/online')
    return { data }
  } catch (e) {
    say((e as Error).message)
    return null
  }
}

// MARK: jobs

const active = signal<Job[]>([])
/** Jobs that are running or waiting, oldest first. */
export const useJobs = (): Job[] => active.use()
export function useJob(id?: number | null): Job | undefined {
  const now = active.use().find((j) => j.id === id)
  const last = useData<Job>(id == null || now ? null : `jobs/${id}`, { quiet: true })
  return now ?? last
}
export const useProjectJob = (project: Project | undefined, kind: string): Job | undefined => useJob(project?.jobs[kind]?.id)

/** Show a job as soon as it's asked for, before the stream tells of it. */
const startWatching = (job: Job) => { if (isActive(job)) active.set((now) => now.some((j) => j.id === job.id) ? now : [...now, job]) }

export const pause = (j: Job) => act('POST', `jobs/${j.id}/pause`)
export const resume = (j: Job) => act('POST', `jobs/${j.id}/resume`)
export const cancel = (j: Job) => act('POST', `jobs/${j.id}/cancel`)

export const engine = signal<EngineState>({ phase: 'connecting' })
export const filmNotice = signal<{ project: string; notice: string } | null>(null)

/** What moves while a job runs. The big lists follow more slowly. */
const FAST = /^(events|projects|events\/[^/]+\/summary)$/
const SLOW = /^events\/[^/]+\/(files|segments|people)$|^music$/
let fastAt = 0, slowAt = 0, later: ReturnType<typeof setTimeout> | undefined

function moved() {
  const now = Date.now()
  if (now - fastAt < 900) { later ??= setTimeout(() => { later = undefined; moved() }, 1000); return }
  fastAt = now
  void refresh((p) => FAST.test(p))
  if (now - slowAt > 2500) { slowAt = now; void refresh((p) => SLOW.test(p)) }
}

/** Follow the main process: the engine's state, and its jobs. Call once. */
export function follow(): void {
  const d = window.desktop
  const set = (s: EngineState) => { const was = engine.get().phase; engine.set(s); if (s.phase === 'connected' && was !== 'connected') { void refresh(); void refreshSlow('machines') } }
  d.on('engine-state', set)
  d.on('jobs', (jobs) => { active.set([...jobs].sort((a, b) => a.id - b.id)); moved() })
  d.on('job-finished', (job) => { know(`jobs/${job.id}`, job); void refresh(); if (job.kind === 'analyze' || job.kind === 'copy') void refreshSlow('events'); if (job.kind === 'songs') void refreshSlow(`projects/${job.target}/songs`); if (job.kind === 'runtime') void refreshSlow('machines') })
  void d.engineState().then((s) => { active.set(s.active); set(s.state) })
}

// MARK: what many views ask for

export const useEvents = (): FootageEvent[] => useData<FootageEvent[]>('events') ?? []
export const useProjects = (): Project[] => useData<Project[]>('projects') ?? []
export const usePeople = (): Person[] => useData<Person[]>('people') ?? []
export const useTracks = (): Track[] => useData<Track[]>('music') ?? []
export const useSettings = (): AppSettings | undefined => useData<AppSettings>('settings')
export const useSummary = (event?: string): EventSummary => useData<EventSummary>(event ? `events/${event}/summary` : null) ?? {}
/** Ollama and LM Studio on this computer. Asked again every so often while someone may be opening one. */
export const useLocalApps = (every?: number): LocalApp[] | undefined => useData<LocalApp[]>('apps', { quiet: true, every })
export const useMachines = (): MachineList | undefined => useData<MachineList>('machines', { slow: true, quiet: true, every: 60_000 })

// MARK: pictures

const part = (path: string) => encodeURIComponent(path)
/** A frame of a video, `w` pixels wide, in a clip's color (`look`) or through a camera's LUT. */
export const frame = (path: string | null | undefined, at = 0, w = 480, { look, lut }: { look?: string; lut?: string | null } = {}): string | undefined => path
  ? `media://frame/${part(path)}?at=${at.toFixed(2)}&w=${w}${look ? `&look=${encodeURIComponent(look)}` : ''}${lut ? `&lut=${lut}` : ''}` : undefined
/** A file as it is: a face, a song, a video. */
export const file = (path: string | null | undefined): string | undefined => path ? `media://local/${part(path)}` : undefined
export const cover = (song: string): string => `media://cover/${part(song)}`
