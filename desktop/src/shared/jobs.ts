import type { Job } from './types'

/** A job in plain words: "analyzing “Tahoe summer”". */
export function doing(job: Job, name: string): string {
  const n = `“${name}”`
  switch (job.kind) {
    case 'analyze': return `analyzing ${n}`
    case 'story': return `proposing a story for ${n}`
    case 'plan': return `cutting ${n}`
    case 'render': return `exporting ${n}`
    case 'change': return `changing the cut of ${n}`
    case 'title': return `thinking of titles for ${n}`
    case 'chapters': return `thinking of chapter cards for ${n}`
    case 'paint': return `painting titles for ${n}`
    case 'songs': return `thinking of music for ${n}`
    case 'previews': return `making previews for ${n}`
    case 'music': return 'reading new music'
    case 'copy': return `copying the videos of ${n}`
    case 'download': return isPainter(job) ? 'downloading the Titles AI' : 'downloading AI models'
    case 'runtime': return 'getting the built-in AI ready'
    default: return 'working'
  }
}

/** The download of what paints title pictures, which goes on beside everything else. */
export const isPainter = (job: Job): boolean => job.options?.models?.[0] === 'painter'

/** 0 to 1: finished stages count whole, the running one by its share. A stage that finished without counting
 *  anything was only a check (an export first looks for deleted previews), so it isn't part of the work. */
export function fraction(job: Job): number {
  const work = job.stages.filter((s) => s.state !== 'done' || s.total)
  if (!work.length) return job.stages.length ? 1 : 0
  return work.reduce((sum, s) => sum + (s.state === 'done' ? 1 : s.state === 'running' && s.total ? (s.done ?? 0) / s.total : 0), 0) / work.length
}

/** What went wrong, without the Python error's type name. */
export function errorText(job: Job): string {
  const words = job.error?.includes(': ') ? job.error.slice(job.error.indexOf(': ') + 2) : job.error ?? ''
  if (/^no valid reply/i.test(words)) return 'The AI’s answers couldn’t be used'
  return words && words[0]!.toUpperCase() + words.slice(1)
}

export const isActive = (job?: Job | null): boolean => !!job && ['queued', 'running', 'paused'].includes(job.state)
