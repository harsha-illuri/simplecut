/** What a film is made of, worked out ahead of playing it: where each clip and each stretch of music sits. */

export const FPS = 30

/** The film's shapes, and their frames in the preview. An export has its own size (engine/framing.py). */
export type Aspect = 'wide' | 'tall' | 'classic'
export const FRAMES: Record<Aspect, readonly [number, number]> = { wide: [1280, 720], tall: [720, 1280], classic: [960, 720] }

export interface Clip {
  id: string
  url: string
  /** Seconds into the recording. */
  takeIn: number
  takeOut: number
  /** Its color, as the engine's query for a table: "exposure=12&look=warm". */
  look?: string
  view?: View
  /** 0.5 is half as fast. A clip at another speed plays without its own sound. */
  speed?: number
  title?: Title
  /** An opening title's picture ahead of the clip with the same id. It has no color, framing or words of its own. */
  opening?: boolean
}

/** How a clip is framed: 100 is the whole picture; x and y go from -100 to 100 of the room there is; degrees clockwise.
 * `path`, instead of x and y: [second of the recording, x, y], in a straight line from one to the next. `fill`: no bars. */
export interface View { zoom?: number; x?: number; y?: number; turn?: number; fill?: boolean; path?: [number, number, number][] }

/** Where a framing that moves is at a second of the recording. */
export function placeAt(view: View | undefined, t: number): { x: number; y: number } {
  const path = view?.path
  if (!path?.length) return { x: view?.x ?? 0, y: view?.y ?? 0 }
  const i = path.findIndex((p) => p[0] > t), b = path[i < 0 ? path.length - 1 : i]!, a = path[i - 1] ?? b
  const k = i <= 0 || b[0] === a[0] ? 1 : (t - a[0]) / (b[0] - a[0])
  return { x: a[1] + (b[1] - a[1]) * k, y: a[2] + (b[2] - a[2]) * k }
}

/** Words over a clip's first seconds, as a picture of the whole film frame that fades in and out. */
export interface Title { url: string; seconds: number }
export const TITLE_FADE = 0.5

/** A themed title comes apart into lines, which fade and rise into place one after another. `cuts` are where, in pixels
 * from the top; the export does the same (render_clip in spike/render.py). */
export function linesOf(cuts: number[], frame: number, t: number): { top: number; height: number; y: number; alpha: number }[] {
  return cuts.slice(1).map((bottom, i) => {
    const since = t - i * 0.15, left = 1 - Math.min(1, Math.max(0, since / 1.1)), top = cuts[i]!
    return { top, height: bottom - top, y: top + frame * 0.05 * left ** 4, alpha: Math.min(1, Math.max(0, since / 0.6)) }
  })
}
export const titleShows = (title: Title, length: number, t: number): number => {
  const end = Math.min(title.seconds, length)
  return Math.max(0, Math.min(1, t / TITLE_FADE, (end - t) / TITLE_FADE))
}

/** A song under part of the film, as the engine hands it over. */
export interface MusicPiece {
  url: string
  at: number
  length: number
  /** Where in the song it starts, and how long the song is: it repeats when the piece outlasts it. */
  offset: number
  duration: number
}

export interface Film {
  /** 16:9 unless it says so. */
  aspect?: Aspect
  clips: Clip[]
  music: MusicPiece[]
  musicLevel: number
  naturalLevel: number
  /** How firmly sound in the clips pushes the music down (the export's ratio); null leaves it alone. */
  duck: number | null
}

export interface PlacedClip extends Clip {
  index: number
  start: number
  end: number
  /** The first frame shown, on the recording's own frame grid (the export picks the same one). */
  firstFrame: number
  frames: number
}

/** A stretch of one file on the film's timeline. */
export interface Stretch {
  url: string
  at: number
  from: number
  length: number
  /** For music: which piece, so its fades apply. */
  piece?: number
}

/** Clips end to end, each a whole number of frames long. */
export function place(clips: Clip[]): PlacedClip[] {
  let frame = 0
  return clips.map((c, index) => {
    const frames = Math.max(1, Math.round((c.takeOut - c.takeIn) / (c.speed ?? 1) * FPS))
    const placed = { ...c, index, frames, firstFrame: Math.ceil(c.takeIn * FPS - 1e-6), start: frame / FPS, end: (frame + frames) / FPS }
    frame += frames
    return placed
  })
}

/** The clip playing at a film time: the last one that has started. */
export function clipAt(clips: PlacedClip[], t: number): PlacedClip | undefined {
  let lo = 0
  let hi = clips.length - 1
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1
    if (clips[mid]!.start <= t + 1e-6) lo = mid
    else hi = mid - 1
  }
  return clips[lo]
}

/** Two seconds of the next song fading in over the last. */
export const CROSSFADE = 2

export function musicStretches(music: MusicPiece[], filmLength: number): Stretch[] {
  const out: Stretch[] = []
  music.forEach((p, piece) => {
    if (p.at >= filmLength || p.duration <= 0) return
    const end = Math.min(filmLength, p.at + p.length + CROSSFADE)  // it runs on while the next song, or silence, fades in
    let at = p.at
    let from = p.offset % p.duration
    while (at < end - 0.01) {
      const length = Math.min(p.duration - from, end - at)
      out.push({ url: p.url, at, from, length, piece })
      at += length
      from = 0
    }
  })
  return out
}

/** How loud a piece is at a film time, before the music level: 0 to 1 over its crossfades. The one the film ends on doesn't fade. */
export function pieceFade(music: MusicPiece[], piece: number, t: number, filmLength: number): number {
  const p = music[piece]!
  const rise = p.at === 0 ? 1 : (t - p.at) / CROSSFADE
  const fall = p.at + p.length >= filmLength - 0.05 ? 1 : 1 - (t - (p.at + p.length)) / CROSSFADE
  return Math.max(0, Math.min(1, rise, fall))
}
