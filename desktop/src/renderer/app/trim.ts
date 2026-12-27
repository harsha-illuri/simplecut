import type { TimelineClip } from '../../shared/types'

/** Dragging one edge of a clip: where it may go, and beats for the end to click onto. */
const LEAST = 1, MOST = 20, SNAP = 0.25  // seconds; the engine's own limits

const round = (x: number) => Math.round(x * 100) / 100
const clamp = (x: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, x))
export type Span = [start: number, end: number]

export const limits = (c: TimelineClip): Span => [Math.min(c.min_in, c.in), Math.max(c.max_out, c.out)]

/** The clip's in and out with one edge moved to `to`, inside the footage it may use and 1 to 20 seconds long. */
export function trimTo(c: TimelineClip, edge: 'start' | 'end', to: number, beats: number[], free: boolean): Span {
  const [lo, hi] = limits(c)
  if (edge === 'start') return [round(clamp(to, Math.max(lo, c.out - MOST), c.out - LEAST)), c.out]
  const least = c.in + LEAST, most = Math.min(hi, c.in + MOST), end = clamp(to, least, most)
  if (!free && beats.length) {
    const film = c.start + (end - c.in) / c.speed, beat = beats.reduce((a, b) => Math.abs(b - film) < Math.abs(a - film) ? b : a)
    const on = c.in + (beat - c.start) * c.speed
    if (Math.abs(beat - film) <= SNAP && on >= least && on <= most) return [c.in, round(on)]
  }
  return [c.in, round(end)]
}

/** The exported end of a clip on a beat can sit a little past the footage it may use; keep both edges inside. */
export const allowed = (c: TimelineClip, [a, b]: Span): Span => [a, b > c.max_out && c.max_out - a >= LEAST ? c.max_out : b]
