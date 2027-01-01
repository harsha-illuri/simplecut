import type { Aspect } from '../../player/film'
import type { EventKind, Marker, ProjectMusic, Track } from '../../shared/types'

/** Times, lengths and names the way people read them. */

const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`
export { plural }

/** 0:09, 8:49, 1:02:03. */
export function timecode(seconds: number): string {
  const s = Math.round(seconds), two = (n: number) => String(n).padStart(2, '0')
  return s >= 3600 ? `${Math.floor(s / 3600)}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}` : `${Math.floor(s / 60)}:${two(s % 60)}`
}

export function minutes(m: number): string {
  if (m < 1) return m <= 0 ? '0 min' : `${Math.max(1, Math.round(m * 60))} s`
  return m >= 60 ? `${Math.floor(m / 60)} h ${String(Math.floor(m) % 60).padStart(2, '0')} min` : `${Math.round(m)} min`
}
export const duration = (seconds: number): string => seconds < 60 ? 'under a minute' : minutes(seconds / 60)

/** "About 5 min left", "About 1½ hours left": no more exact than anyone can be. */
export function timeLeft(seconds: number): string {
  const m = seconds / 60, hours = Math.round(m / 30) / 2
  if (m < 1.5) return 'About a minute left'
  if (m < 55) return `About ${m < 10 ? Math.round(m) : Math.round(m / 5) * 5} min left`
  return `About ${hours <= 1 ? 'an hour' : `${Math.floor(hours)}${hours % 1 ? '½' : ''} hours`} left`
}

// Dates from the engine carry the camera's own clock. They are shown as the camera showed them, wherever this
// computer is now: read as if they were GMT, written in GMT.
const wall = (iso: string): Date | null => {
  const m = /^(\d{4}-\d{2}-\d{2})(?:T(\d{2}:\d{2}))?/.exec(iso)
  return m ? new Date(`${m[1]}T${m[2] ?? '00:00'}:00Z`) : null
}
const show = (d: Date, o: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat('en-US', { ...o, timeZone: 'UTC' }).format(d).replaceAll('\u202f', ' ')
export const dayLabel = (iso: string): string => { const d = wall(iso); return d ? show(d, { month: 'short', day: 'numeric' }) : iso }
/** "Mar 2 at 10:01 AM". */
export function wallClock(iso: string, part: 'both' | 'time' = 'both'): string {
  const d = wall(iso)
  if (!d) return iso
  const time = show(d, { hour: 'numeric', minute: '2-digit' })
  return part === 'time' ? time : `${dayLabel(iso)} at ${time}`
}
/** "Jul 10–15", "Feb 16–Mar 4", "Jul 12". */
export function dayRange(dates?: string[]): string | null {
  const [a, b] = dates ?? []
  if (!a || !b) return null
  if (a === b) return dayLabel(a)
  const same = a.slice(0, 7) === b.slice(0, 7)
  return `${dayLabel(a)}–${same ? Number(b.slice(8, 10)) : dayLabel(b)}`
}
/** Chapter names as people read them: ISO dates become "Mar 3", and "Day Mar 3" just "Mar 3". */
export function chapterTitle(name: string): string {
  let out = name.replace(/\d{4}-\d{2}-\d{2}/g, dayLabel)
  if (/^Day [A-Za-z]/.test(out)) out = out.slice(4)
  const twice = /^(.+) \((.+)\)$/.exec(out)
  return twice && twice[1] === twice[2] ? twice[1]! : out
}

export function bytes(n: number): string {
  let v = n, i = 0
  const units = ['bytes', 'KB', 'MB', 'GB', 'TB']
  while (v >= 1000 && i < 4) { v /= 1000; i++ }
  return `${i < 2 ? Math.round(v) : v >= 100 ? Math.round(v) : v.toFixed(i === 2 ? 1 : 2).replace(/\.?0+$/, '')} ${units[i]}`
}
const clock = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' })
export const timeOfDay = (unix: number): string => clock.format(unix * 1000)

const relative = new Intl.RelativeTimeFormat('en', { numeric: 'auto' })
export function ago(unix: number): string {
  const s = unix - Date.now() / 1000
  for (const [unit, size] of [['year', 31536000], ['month', 2592000], ['week', 604800], ['day', 86400], ['hour', 3600], ['minute', 60]] as const) if (-s >= size) return relative.format(Math.round(s / size), unit)
  return 'just now'
}

export const KINDS: { value: EventKind; label: string }[] = [{ value: 'trip', label: 'Trip' }, { value: 'party', label: 'Party' }, { value: 'everyday', label: 'Everyday' }, { value: 'other', label: 'Other' }]
export const kindLabel = (k: EventKind): string => KINDS.find((x) => x.value === k)?.label ?? k

/** The shapes a film can have. */
export const SHAPES: { value: Aspect; label: string; note: string }[] = [{ value: 'wide', label: 'Wide', note: '16:9, for TVs and computers.' }, { value: 'tall', label: 'Tall', note: '9:16, for phones held upright.' }, { value: 'classic', label: '4:3', note: '4:3, for tablets and folding phones.' }]

/** Why a part of a recording can't be used (codes from spike/shots.py and spike/describe.py). */
const REASONS: Record<string, string> = {
  black: 'too dark', dark: 'too dark', blur: 'blurry', duplicate: 'same as another shot', too_short: 'under a second long', pocket: 'filmed in a pocket', floor: 'pointing at the floor',
  shaky: 'too shaky', obstructed: 'view blocked', accidental: 'filmed by accident', not_described: "the AI couldn't describe it", other: 'poor picture',
}
export const reasonWords = (code: string | null): string => REASONS[code ?? 'other'] ?? code!

export const baseName = (path: string): string => path.split(/[/\\]/).at(-1) ?? path
export const list = (names: string[]): string => names.length > 2 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)}` : names.join(' and ')
export const capital = (s: string): string => s.slice(0, 1).toUpperCase() + s.slice(1)

const mac = window.desktop?.platform === 'darwin'
export const here = {
  mac,
  /** "This Mac", "This PC". */
  computer: mac ? 'Mac' : window.desktop?.platform === 'win32' ? 'PC' : 'computer',
  files: mac ? 'Finder' : window.desktop?.platform === 'win32' ? 'File Explorer' : 'Files',
  trash: window.desktop?.platform === 'win32' ? 'Recycle Bin' : 'Trash',
  /** How a shortcut is written here. */
  key: (k: string) => mac ? `⌘${k}` : `Ctrl+${k}`,
}

/** A marked moment, named by its note. */
export const markerLabel = (m: Marker): string => m.note ? `“${m.note}”` : 'a moment you marked'
export const markerSubject = (m: Marker): string => m.note ? `Your marked moment “${m.note}”` : 'A moment you marked'

/** Credits owed for the film's music (CC BY and friends). */
export function musicCredits(music: ProjectMusic | undefined, tracks: Track[]): string[] {
  const used = new Set(music?.pieces.map((p) => p.track))
  return tracks.filter((t) => used.has(t.id) && t.license?.startsWith('CC BY')).map((t) => `${t.title}${t.artist ? ` by ${t.artist}` : ''} (${t.license})`)
}
