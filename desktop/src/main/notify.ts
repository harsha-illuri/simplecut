import { basename, dirname } from 'node:path'
import { BrowserWindow, Notification } from 'electron'
import { doing, errorText } from '../shared/jobs'
import type { AppSettings, FootageEvent, Job, Project } from '../shared/types'
import type { Engine } from './engine'

export async function nameOf(engine: Engine, job: Job): Promise<string> {
  const [events, projects] = await Promise.all([engine.get<FootageEvent[]>('events'), engine.get<Project[]>('projects')])
  return events?.find((e) => e.id === job.target)?.name ?? projects?.find((p) => p.id === job.target)?.title ?? ''
}

/** What to say about a finished job, if Settings › Overnight asks for it. */
export function words(job: Job, name: string, n: AppSettings['notifications']): { title: string; body: string } | null {
  if (!n.enabled) return null
  if (job.state === 'failed') return n.failed ? { title: `Couldn't finish ${doing(job, name)}`, body: errorText(job) || 'Open SimpleCut to see what happened.' } : null
  if (job.state !== 'done') return null
  if (job.kind === 'analyze' && n.analysed) return { title: `“${name}” is analyzed`, body: 'Its footage is ready for a film.' }
  if ((job.kind === 'plan' || job.kind === 'change') && n.cut_ready) return { title: `The cut of “${name}” is ready to watch`, body: '' }
  if (job.kind === 'story' && n.cut_ready && !job.options?.auto) return { title: `A story for “${name}” is ready`, body: 'Answer a few questions to make the cut.' }
  if (job.kind === 'render' && n.exported) {
    const saved = job.stages.at(-1)?.summary?.saved
    return { title: `“${name}” is exported`, body: typeof saved === 'string' ? `Saved to ${basename(dirname(saved))}.` : '' }
  }
  return null
}

/** Only while SimpleCut isn't the app in front. */
export async function finished(engine: Engine, job: Job): Promise<void> {
  if (process.env.SIMPLECUT_TEST === '1' || BrowserWindow.getFocusedWindow()) return
  const settings = await engine.get<AppSettings>('settings')
  const said = settings && words(job, await nameOf(engine, job), settings.notifications)
  if (!said) return
  const note = new Notification(said)
  note.on('click', () => { const w = BrowserWindow.getAllWindows()[0]; w?.show(); w?.focus() })
  note.show()
}
