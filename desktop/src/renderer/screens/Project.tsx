import { createContext, type ReactNode, useContext, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { AppBar, Button, menuButton, type Stage } from '../components'
import { isActive } from '../../shared/jobs'
import type { FootageEvent, Job, Plan, Project, ProjectMusic, Timeline } from '../../shared/types'
import { act, useData, useEvents, useJobs, useProjectJob } from '../app/api'
import { useFiles, useSummaries } from '../app/library'
import { cutTimeline, go, type Page, place } from '../app/state'
import { WorkButtons } from '../app/Work'
import { dayRange, duration, here, minutes, plural, timecode } from '../app/words'
import { AnalyzePage } from './Analyze'
import { AudioPage } from './Audio'
import { CutPage } from './Cut'
import { DeliverPage } from './Deliver'
import { RecordingsGrid } from './EventPage'
import { Analysis } from './Home'
import { StoryPage } from './Story'

const PAGES: { id: Page; label: string }[] = [{ id: 'media', label: 'Media' }, { id: 'analyze', label: 'Analyze' }, { id: 'story', label: 'Story' }, { id: 'cut', label: 'Cut' }, { id: 'audio', label: 'Audio' }, { id: 'deliver', label: 'Deliver' }]

const Bar = createContext<HTMLElement | null>(null)
/** What a page can do, at the right end of the bar. */
export function BarActions({ children }: { children: ReactNode }) {
  const bar = useContext(Bar)
  return bar && createPortal(children, bar)
}

export const useFilmEvents = (project: Project): FootageEvent[] => { const all = useEvents(); return project.events.flatMap((id) => all.find((e) => e.id === id) ?? []) }
export const usePlan = (project: Project): Plan | null | undefined => useData<Plan | null>(`projects/${project.id}/plan`)
export const useTimeline = (project: Project): Timeline | null | undefined => useData<Timeline | null>(project.has_plan ? `projects/${project.id}/timeline` : null)
export const useFilmMusic = (project: Project): ProjectMusic | undefined => useData<ProjectMusic>(`projects/${project.id}/music`)

/** Roughly how long the last stage of an analysis still takes. */
function timeLeft(job: Job | undefined): string | null {
  const s = job?.stages.at(-1)
  if (job?.state !== 'running' || s?.state !== 'running' || !s.started || !s.total || !s.done || s.done < 3) return null
  return `About ${duration((Date.now() / 1000 - s.started) / s.done * (s.total - s.done))} left`
}

/** One film: its six pages, in the order the work goes. */
export function ProjectWindow({ project: p }: { project: Project }) {
  const { page, clip } = place.use(), [bar, setBar] = useState<HTMLElement | null>(null)
  const events = useFilmEvents(p), music = useFilmMusic(p), timeline = useTimeline(p), jobs = useJobs()
  const busy: Record<string, boolean> = { story: isActive(useProjectJob(p, 'story')), plan: isActive(useProjectJob(p, 'plan')), render: isActive(useProjectJob(p, 'render')) }
  const all = useSummaries(p.events)
  const clips = all.reduce((n, s) => n + (s.files ?? 0), 0), days = new Set(all.flatMap((s) => Object.keys(s.per_day ?? {}))).size
  const marks: Record<Page, Stage['mark']> = {
    media: 'done', analyze: p.events_ready ? 'done' : events.some((e) => e.analysis === 'analysing') ? 'working' : 'attention',
    story: busy.story ? 'working' : p.has_story ? 'done' : p.events_ready ? 'attention' : undefined, cut: busy.plan ? 'working' : p.has_plan ? 'attention' : undefined,
    audio: music?.ready ? 'done' : undefined, deliver: busy.render ? 'working' : p.has_render ? 'done' : undefined,
  }
  const inClip = page === 'cut' && clip && p.has_plan
  const back = () => { const now = place.get(); go(now.page === 'cut' && now.clip ? { clip: false } : { project: null, section: 'projects' }) }
  useEffect(() => window.desktop.on('menu', (c) => {
    if (document.querySelector('dialog[open]')) return
    if (c === 'back') back()
  }), [])
  useEffect(() => {
    const press = (e: KeyboardEvent) => {
      const i = Number(e.key) - 1
      if ((here.mac ? e.metaKey : e.ctrlKey) && !e.shiftKey && !e.altKey && PAGES[i] && !document.querySelector('dialog[open]')) { e.preventDefault(); go({ page: PAGES[i].id, clip: cutTimeline.get() }) }
    }
    window.addEventListener('keydown', press)
    return () => window.removeEventListener('keydown', press)
  }, [])
  const making = useRef(false)  // a film that made itself opens its cut, unless the person went elsewhere meanwhile
  useEffect(() => { if (making.current && p.has_plan && place.get().page === 'story') go({ page: 'cut', clip: cutTimeline.get() }); making.current = !!p.auto && !p.has_plan }, [p.auto, p.has_plan])
  const left = events.map((e) => timeLeft(jobs.find((j) => j.id === e.job))).find(Boolean)
  const [clipNote, setClipNote] = useState<string | null>(null)
  const note = (inClip ? clipNote : null) ?? left ?? (timeline && page !== 'media' && page !== 'analyze' ? `${timecode(timeline.runtime_s)} · ${plural(timeline.clips.length, 'clip')}` : clips ? `${plural(clips, 'clip')} from ${plural(days, 'day')}` : undefined)
  const stages = PAGES.map((x, i) => ({ ...x, mark: marks[x.id], title: `${x.label} (${here.key(String(i + 1))})` }))
  return <div className="project">
    <AppBar title={p.title} note={note} stages={stages} stage={page} onStage={(id) => go({ page: id as Page, clip: cutTimeline.get() })} onBack={back} backId="backToLibrary" backLabel={`${inClip ? 'Back to the storyboard' : 'Back to your films'} (${here.key('[')})`}>
      <span className="row nowrap" ref={setBar} /><WorkButtons />
    </AppBar>
    <Bar.Provider value={bar}>
      {page === 'media' ? <MediaPage project={p} /> : page === 'analyze' ? <AnalyzePage project={p} /> : page === 'story' ? <StoryPage project={p} /> : page === 'cut' ? <CutPage project={p} onNote={setClipNote} /> : page === 'audio' ? <AudioPage project={p} /> : <DeliverPage project={p} />}
    </Bar.Provider>
  </div>
}

/** The events this film draws on and every recording in them. */
function MediaPage({ project: p }: { project: Project }) {
  const events = useFilmEvents(p), others = useEvents().filter((e) => !p.events.includes(e.id)), all = useSummaries(events.map((e) => e.id)), files = useFiles(events.map((e) => e.id))
  const set = (ids: string[]) => act('PATCH', `projects/${p.id}`, { events: ids })
  return <main className="page scroll"><header className="row between"><h1 className="type-screen-title" title="The events this film draws on and every recording in them. Files stay where they are.">Media</h1>
    <Button icon="plus" disabled={!others.length} title={others.length ? "Draw on another event's footage too. The next cut uses it; the current cut stays until you cut again." : 'Every event is in this film'} data-testid="addEventToFilm"
      {...menuButton('Add event', others.map((e) => ({ label: e.name, onSelect: () => set([...p.events, e.id]) })))}>Add event</Button></header>
    {events.map((e, i) => { const s = all[i]!, f = files[i]
      return <section key={e.id} className="stack"><div className="row"><h2 className="type-panel-title">{e.name}</h2><span className="note quiet">{[dayRange(s.dates), s.minutes !== undefined ? minutes(s.minutes) : null, s.recordings !== undefined ? plural(s.recordings, 'recording') : null].filter(Boolean).join(' · ')}</span><Analysis event={e} /><span className="grow" />
        <Button size="sm" variant="ghost" flush="end" disabled={events.length === 1} title={events.length === 1 ? 'A film needs at least one event' : `This film stops drawing on ${e.name}; the event stays in the library`} onClick={() => set(p.events.filter((x) => x !== e.id))}>Remove from film</Button></div>
        {f && <RecordingsGrid event={e} files={f} project={p} />}</section>
    })}
  </main>
}
