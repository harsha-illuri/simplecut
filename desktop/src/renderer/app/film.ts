import { useCallback, useEffect, useRef, useState } from 'react'
import { type Aspect, type Clip, type Film, FPS, type View } from '../../player/film'
import { FilmPlayer, type Trial } from '../../player/player'
import type { ClipColor, ClipTitle, Framing, Plan, Project, ProjectMusic, Take, Timeline } from '../../shared/types'
import { file, useData, useTracks } from './api'
import { recordingsOpen, settingsOpen } from './state'

const DUCK = { off: null, a_little: 4, a_lot: 8 }

/** A clip's color as the engine's query for a table, or nothing when it's as filmed. */
export function lookOf(color: ClipColor | undefined): string | undefined {
  const { auto: _, of: __, ...values } = color ?? {}
  return new URLSearchParams(Object.entries(values).filter(([, v]) => v).map(([k, v]) => [k, String(v)] as [string, string]).sort(([a], [b]) => a.localeCompare(b))).toString() || undefined
}
/** Whether a title has a picture of its own ahead of the clip, instead of lying over it. */
export const alone = (t: ClipTitle): boolean => t.place === 'opening' || t.place === 'card'
export const titlePicture = (t: ClipTitle, aspect: Aspect): string => `media://title/?${new URLSearchParams({ text: t.text, note: t.note ?? '', place: t.place, ...(t.theme && { theme: t.theme }), ...(aspect !== 'wide' && { aspect }) })}`
/** The framing someone gave a clip or a recording, when it was for a film of this shape. */
export const ownFrame = (f: Framing | undefined, aspect: Aspect): Framing | undefined => f && Object.keys(f).length && (f.for ?? 'wide') === aspect ? f : undefined
/** A framing as the sliders show it. One that moves: where it starts. */
export const asSet = (v: View | null | undefined, fill: number | null): Framing => !v ? {} : v.fill ? { zoom: Math.min(400, fill ?? 100) } : v.path?.length ? { zoom: v.zoom, x: v.path[0]![1], y: v.path[0]![2] } : { zoom: v.zoom, x: v.x, y: v.y, turn: v.turn }

/** The film as it exports: clips on the beat, the chosen songs under them. */
export function filmOf(plan: Plan, timeline: Timeline | null | undefined, takes: Take[], music: ProjectMusic | undefined, songs: { id: string; path: string; duration: number; missing: boolean }[], aspect: Aspect = 'wide'): Film {
  const clips = plan.chapters.flatMap((c, ci) => c.slots.flatMap((s, si): Clip[] => {
    const t = timeline?.clips.find((x) => x.chapter === ci && x.index === si && x.shot === s.shot) ?? s
    const steady = 'steady' in t && typeof t.steady === 'object' ? t.steady : null, from = steady?.from ?? 0
    const view: View | undefined = ownFrame(s.frame, aspect) ?? ('view' in t ? t.view : null) ?? undefined
    const id = `${ci}.${si}`, opening = 'opening' in t ? t.opening : null
    return [...(opening ? [{ id, url: file(opening.path)!, takeIn: 0, takeOut: opening.length, opening: true }] : []), { id, url: file(steady?.path ?? takes.find((x) => x.id === s.take)?.proxy) ?? '', takeIn: t.take_in - from, takeOut: t.take_out - from,
      look: lookOf(s.color), view: view?.path ? { ...view, path: view.path.map(([at, x, y]) => [at - from, x, y]) } : view, speed: s.speed, title: s.title && !alone(s.title) ? { url: titlePicture(s.title, aspect), seconds: s.title.seconds } : undefined }]
  }))
  const pieces = (music?.pieces ?? []).flatMap((p) => { const s = songs.find((x) => x.id === p.track); return s && !s.missing ? [{ url: file(s.path)!, at: p.at, length: p.length, offset: p.offset, duration: s.duration }] : [] })
  return { aspect, clips: clips.filter((c) => c.url), music: pieces, musicLevel: music?.settings.level ?? 0.3, naturalLevel: music?.settings.natural ?? 1, duck: DUCK[music?.settings.duck ?? 'a_little'] }
}

export interface FilmControl {
  canvas: (el: HTMLCanvasElement | null) => void
  state: 'loading' | 'ready' | 'missing' | 'failed'
  now: number; duration: number; moving: boolean
  /** The clip under the playhead, as "chapter.index". */
  clip: string | null
  /** Counts up each time a changed cut has been read. */
  loads: number
  toggle: () => void; pause: () => void; seek: (t: number) => void; step: (frames: number) => void; shuttle: (key: string) => void
  /** To the start of a clip, unless the playhead is already in it. */
  show: (clip: string) => void
  peek: (url: string | null, t?: number, clip?: string) => void
  /** See a color or a framing before it's saved; null goes back. */
  try: (clip: string, does: Trial | null) => void
  /** The zoom that covers the frame with this clip, when it's the one showing. */
  covers: (clip: string) => number | null
  /** Hear of every frame, for a playhead that moves smoothly. */
  follow: (f: (t: number) => void) => () => void
}

/** Plays a cut from its proxies, on a canvas the page puts where it likes. */
export function useFilm(project: Project, plan: Plan | null | undefined, timeline: Timeline | null | undefined): FilmControl {
  const takes = useData<Take[]>(`projects/${project.id}/takes`), music = useData<ProjectMusic>(`projects/${project.id}/music`), tracks = useTracks()
  const player = useRef<FilmPlayer | null>(null), hearing = useRef(new Set<(t: number) => void>()), told = useRef(0)
  const [made, setMade] = useState(0), [now, setNow] = useState(0), [duration, setDuration] = useState(0), [moving, setMoving] = useState(false), [clip, setClip] = useState<string | null>(null), [loads, setLoads] = useState(0), [state, setState] = useState<FilmControl['state']>('loading')

  const tell = useCallback((t: number, sure = false) => {
    const p = player.current
    if (!p) return
    hearing.current.forEach((f) => f(t))
    setClip(p.clips.findLast((c) => c.start <= t + 1e-3)?.id ?? null)
    setMoving(p.moving)
    if (sure || performance.now() - told.current > 90) { told.current = performance.now(); setNow(t) }
  }, [])

  const canvas = useCallback((el: HTMLCanvasElement | null) => {
    if (!el) { void player.current?.destroy(); player.current = null; return }
    const p = new FilmPlayer(el)
    p.onframe = (t) => tell(t)
    p.onend = () => { setMoving(false); tell(p.time, true) }
    player.current = p
    setMade((n) => n + 1)
  }, [tell])

  const ready = plan && takes && music && (timeline !== undefined || !project.has_plan)
  const film = ready ? filmOf(plan, timeline, takes, music, tracks, project.aspect) : null
  const key = film && JSON.stringify(film)
  useEffect(() => {
    const p = player.current
    if (!film || !p) return
    let old = false
    void (async () => {
      const gone = await window.desktop.missing([...new Set(film.clips.map((c) => decodeURIComponent(c.url.slice('media://local/'.length))))])
      if (old) return
      if (gone.length) { p.pause(); setState('missing'); return }
      try {
        await p.load(film)
        if (old) return
        setDuration(p.duration)
        setState('ready')
        setLoads((n) => n + 1)
        tell(p.time, true)
      } catch { if (!old) setState('failed') }
    })()
    return () => { old = true }
  }, [key, made])  // eslint-disable-line

  const recordings = recordingsOpen.use(), settings = settingsOpen.use(), covered = !!recordings || !!settings
  useEffect(() => { if (covered && player.current?.moving) pause() }, [covered])  // eslint-disable-line

  const after = (p: FilmPlayer | null) => { if (p) { setMoving(p.moving); tell(p.time, true) } }
  const seek = (t: number) => { const p = player.current; if (p) { p.pause(); void p.seek(t).then(() => after(p)); setNow(Math.max(0, Math.min(t, p.duration))) } }
  const play = () => { const p = player.current; if (p) void p.play().then(() => after(p), () => setState('failed')) }
  const pause = () => { player.current?.pause(); after(player.current) }
  return {
    canvas, state, now, duration, moving, clip, loads, seek, pause,
    toggle: () => { if (player.current?.moving) pause(); else play() },
    step: (frames) => { const p = player.current; if (p) { p.pause(); seek(p.time + frames / FPS) } },
    shuttle: (k) => {
      const p = player.current
      if (!p) return
      if (k === 'k') pause()
      if (k === 'j') { const on = p.playing; p.pause(); void p.seek(p.time - 2).then(() => { if (on) play(); else after(p) }) }
      if (k === 'l') { if (p.moving) { p.skim(Math.min(p.rate * 2, 8)); setMoving(true) } else play() }
    },
    show: (i) => { const p = player.current, mine = p?.clips.filter((x) => x.id === i); if (p && mine?.length && !mine.some((c) => p.time >= c.start - 1e-3 && p.time < c.end)) void p.seek(mine[0]!.start).then(() => after(p)) },
    peek: (url, t, clip) => { void player.current?.peek(url, t, clip) },
    covers: (clip) => player.current?.covers(clip) ?? null,
    try: (clip, does) => { void player.current?.try(clip, does) },
    follow: (f) => { hearing.current.add(f); return () => { hearing.current.delete(f) } },
  }
}
