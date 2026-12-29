import type { Project, RecordingsTarget, SettingsPane } from '../../shared/types'
import { signal } from './signal'

export type Section = 'projects' | 'events' | 'people' | 'music'
export type Page = 'media' | 'analyze' | 'story' | 'cut' | 'audio' | 'deliver'
/** Where the main window is. A film's page is kept here so that anything can open one. */
export interface Place { section: Section; event: string | null; project: string | null; page: Page; /** On the Cut page: the selected clip on its own, instead of the storyboard. */ clip: boolean }
export const place = signal<Place>({ section: 'projects', event: null, project: null, page: 'story', clip: false })

export const go = (to: Partial<Place>): void => place.set((now) => ({ ...now, ...to }))
export const nextStep = (p: Project): Page => p.auto && !p.has_plan ? 'story' : !p.events_ready ? 'analyze' : !p.has_story || !p.has_plan ? 'story' : p.has_render ? 'deliver' : 'cut'
export const openProject = (p: Project): void => go({ project: p.id, page: nextStep(p), clip: cutTimeline.get() })

/** Sheets the menu bar and dropped footage open. */
export const newEvent = signal<{ paths: string[] } | null>(null)
export const newProject = signal(false)
/** How many videos are being added to an event right now, by its id. The window doesn't wait: a slow drive can take minutes. */
export const adding = signal<Readonly<Record<string, number>>>({})
/** Footage dropped while an event's page is open. */
export const droppedOnEvent = signal<string[]>([])

// MARK: what opens over the whole app

export const settingsOpen = signal<{ pane?: SettingsPane } | null>(null)
export const openSettings = (pane?: SettingsPane): void => settingsOpen.set({ pane })
export const recordingsOpen = signal<RecordingsTarget | null>(null)
export const openRecordings = (target: RecordingsTarget): void => recordingsOpen.set(target)

// MARK: small choices this computer remembers

export function remembered(key: string, first: boolean) {
  const s = signal(localStorage.getItem(key) === null ? first : localStorage.getItem(key) === 'true')
  return { ...s, set: (v: boolean) => { localStorage.setItem(key, String(v)); s.set(v) } }
}
/** The Cut page opens on the timeline instead of the storyboard. */
export const cutTimeline = remembered('cutTimeline', false)
export const copyFootage = remembered('copyFootage', false)
/** The introduction has been seen, or skipped. */
export const welcomed = remembered('welcomed', false)
/** Asked for again, from the Help menu. */
export const welcome = signal(false)
export const instrumentalOnly = remembered('musicInstrumental', true)

// MARK: asking first

export interface Question { title: string; note?: string; action: string; danger?: boolean; id?: string; /** What saying no does, when it's more than nothing. */ cancel?: string }
export const question = signal<(Question & { answer: (yes: boolean) => void }) | null>(null)
/** Ask before something that can't be undone with one press. */
export const confirm = (q: Question): Promise<boolean> => new Promise((answer) => question.set({ ...q, answer }))
