import { useState } from 'react'
import { Button, Checkbox, Composer, FilmCard, Icon, Mark, menuAt, Notice, Popover, SegmentedControl, Sheet, Status, Stepper, TextArea, TextField, type Dot } from '../components'
import type { Aspect } from '../../player/film'
import { fraction } from '../../shared/jobs'
import type { FootageEvent, Project } from '../../shared/types'
import { act, frame, useEvents, useJob, useJobs, useProjects, useSettings, useSummary } from '../app/api'
import { adding, confirm, newEvent, newProject, openProject } from '../app/state'
import { useTimeline } from './Project'
import { ago, capital, SHAPES, dayRange, list, minutes, plural, timecode, timeOfDay } from '../app/words'

/** Say what the film is about and start it, or carry on with one. */
export function Home() {
  const projects = useProjects(), events = useEvents()
  const newest = [...projects].sort((a, b) => b.created - a.created)
  return <div className="page home">
    <h1 className="type-display"><span className="ghost">Pick a folder.</span>Say what mattered.</h1>
    <StartFilm key={events.map((e) => e.id).join()} events={events} />
    <section className="stack" style={{ gap: 18 }}>
      <div className="row between"><h2 className="type-panel-title">{projects.length ? 'Continue editing' : 'No films yet'}</h2>
        <Button size="sm" variant="ghost" flush="end" icon="plus" data-testid="newProject" onClick={() => newProject.set(true)}>New film…</Button></div>
      {!projects.length && <p className="quiet">Say what the film is about above, and SimpleCut makes the first cut by itself.</p>}
      <div className="films">{newest.map((p) => <Film key={p.id} project={p} />)}</div>
    </section>
  </div>
}

const KIND: Record<string, string> = { story: 'Proposing a story', plan: 'Cutting', render: 'Exporting', change: 'Changing the cut', title: 'Thinking of titles', chapters: 'Thinking of chapter cards', paint: 'Painting titles', frame: 'Framing the clips', songs: 'Thinking of music', previews: 'Making previews' }

function Film({ project: p }: { project: Project }) {
  const events = useEvents(), job = useJobs().find((j) => j.target === p.id)
  const length = useTimeline(p)?.runtime_s
  const [words, dot]: [string, Dot] = job ? [`${KIND[job.kind] ?? capital(job.kind)} ${Math.floor(fraction(job) * 100)}%`, 'working']
    : p.auto && !p.has_plan ? [p.events_ready ? 'Making the film' : 'Watching the footage', 'working'] : !p.events_ready ? ['Waiting for analysis', 'idle'] : p.has_render ? ['Exported', 'ready'] : p.has_plan ? ['Ready to review', 'attention'] : [p.has_story ? 'Story ready' : 'Ready', 'ready']
  const names = p.events.map((id) => events.find((e) => e.id === id)?.name).filter(Boolean).join(', ')
  const remove = async () => {
    if (await confirm({ title: `Delete “${p.title}”?`, note: 'Its story and its cut go. Your footage and its analysis stay.', action: 'Delete film', danger: true })) await act('DELETE', `projects/${p.id}`)
  }
  return <FilmCard image={frame(p.poster?.proxy, p.poster?.at, 720)} name={p.title} note={<span className="film-note"><span className={`dot dot-${dot}`} />{words}</span>} time={length ? timecode(length) : undefined}
    title={[names, ago(p.created)].filter(Boolean).join(' · ')} data-testid={`project-${p.title}`} onClick={() => openProject(p)}
    onContextMenu={(e) => menuAt(e, p.title, [{ label: 'Open', onSelect: () => openProject(p) }, null, { label: 'Delete film…', danger: true, onSelect: remove }])} />
}

// MARK: starting one

async function start(title: string, events: string[], brief: string, low: number, high: number, aspect: Aspect): Promise<boolean> {
  const made = await act<Project>('POST', 'projects', { title, events, brief, min_minutes: low, max_minutes: high, aspect, auto: !!brief.trim() })
  if (made) openProject(made.data)
  return !!made
}

/** Under the box for the description: what it's for, and what happens next. */
export const BRIEF_HELP = 'These words matter most. The AI goes by them when it plans the story and picks the moments, so say who and what the film is about, and what to leave out.'
const next = (brief: string, notReady: boolean) => !brief.trim() ? BRIEF_HELP : `SimpleCut does the rest: ${notReady ? 'it goes through the footage, ' : 'it '}plans the story and makes a first cut. You can change all of it afterwards.`

/** The length and events a new film starts with: the first event that's ready, or else the first, and what Settings › New films says. */
function useStart(events: FootageEvent[]) {
  const film = useSettings()?.film
  const [picked, setPicked] = useState<string[] | null>(null)
  const [length, setLength] = useState<[number, number] | null>(null)
  const first = events.find((e) => e.analysis === 'ready') ?? events[0]
  const chosen = (picked ?? (first ? [first.id] : [])).filter((id) => events.some((e) => e.id === id))
  const [low, high] = length ?? ((film?.auto_length ?? true) ? [0, 0] : null) ?? [film?.min_minutes ?? 7, Math.max(film?.max_minutes ?? 10, film?.min_minutes ?? 7)]
  const toggle = (id: string, on: boolean) => setPicked(events.map((e) => e.id).filter((x) => x === id ? on : chosen.includes(x)))
  return { chosen, toggle, low, high, setLength, notReady: chosen.length > 0 && events.some((e) => chosen.includes(e.id) && e.analysis !== 'ready') }
}

function Length({ low, high, onChange }: { low: number; high: number; onChange: (v: [number, number]) => void }) {
  const film = useSettings()?.film
  return <>
    <Checkbox label="As long as it needs" checked={!high} data-testid="lengthAuto" onChange={(on) => onChange(on ? [0, 0] : [film?.min_minutes ?? 7, film?.max_minutes ?? 10])} />
    {!high ? <p className="note quiet">Everything that matters is in. Repeats and clips without much to them stay out.</p> : <>
    <div className="row between"><span>Shortest</span><Stepper label="Shortest" value={low} min={1} max={high} format={(v) => `${v} min`} onChange={(v) => onChange([v, high])} /></div>
    <div className="row between"><span>Longest</span><Stepper label="Longest" value={high} min={low} max={20} format={(v) => `${v} min`} onChange={(v) => onChange([low, v])} /></div></>}
  </>
}
/** The film's shape: for a TV, for a phone held upright, or in between. */
export function Shape({ value, onChange }: { value: Aspect; onChange: (v: Aspect) => void }) {
  return <><SegmentedControl label="Shape" value={value} options={SHAPES.map((s) => ({ value: s.value, label: s.label }))} data-testid="shape" onChange={onChange} />
    <p className="note quiet">{SHAPES.find((s) => s.value === value)!.note}{value !== 'wide' && ' Each clip is framed so the people in it stay in the picture.'}</p></>
}
const lengthWords = (low: number, high: number) => !high ? 'As long as it needs' : low === high ? `${low} min` : `${low}–${high} min`

function EventLine({ event, checked, onChange, prefix = 'pick' }: { event: FootageEvent; checked: boolean; onChange: (on: boolean) => void; prefix?: string }) {
  const s = useSummary(event.id)
  return <div className="event-line"><div className="grow"><Checkbox label={event.name} checked={checked} onChange={onChange} data-testid={`${prefix}-${event.name}`} />
    <p className="note quiet">{[dayRange(s.dates), s.minutes !== undefined ? minutes(s.minutes) : null, s.files ? plural(s.files, 'clip') : null].filter(Boolean).join(' · ')}</p></div><Analysis event={event} /></div>
}

function StartFilm({ events }: { events: FootageEvent[] }) {
  const [brief, setBrief] = useState(''), [aspect, setAspect] = useState<Aspect>('wide'), [busy, setBusy] = useState(false)
  const { chosen, toggle, low, high, setLength, notReady } = useStart(events)
  const named = events.filter((e) => chosen.includes(e.id))
  const first = useSummary(named[0]?.id)
  const words = !named.length ? 'Choose footage' : named.length > 1 ? plural(named.length, 'event') : [named[0]!.name, first.files ? plural(first.files, 'clip') : null].filter(Boolean).join(', ')
  return <div className="stack" style={{ gap: 'var(--space-3)' }}>
    <Composer label="What is this film about?" value={brief} onChange={setBrief} placeholder="Who was there, what happened, how long should it be?" data-testid="startBrief"
      action={<Button variant="primary" size="lg" icon="suggest" disabled={!named.length || busy} title={named.length ? undefined : 'Choose the footage first'} data-testid="startFilm"
        onClick={async () => { setBusy(true); if (!await start(list(named.map((e) => e.name)), chosen, brief, low, high, aspect)) setBusy(false) }}>Start the film</Button>}>
      <Popover label="Footage" trigger={(p) => <Button {...p} variant={named.length ? 'solid' : 'neutral'} icon="folder" data-testid="startEvents">{words}</Button>}>
        <h2 className="type-control-label">Which footage?</h2>
        <div className="popover-list">{events.map((e) => <EventLine key={e.id} event={e} checked={chosen.includes(e.id)} onChange={(on) => toggle(e.id, on)} prefix="start" />)}</div>
        <Button size="sm" icon="plus" onClick={() => newEvent.set({ paths: [] })}>New event…</Button>
      </Popover>
      <Popover label="Length" trigger={(p) => <Button {...p} icon="clock" data-testid="startLength">{lengthWords(low, high)}</Button>}>
        <h2 className="type-control-label">How long?</h2><Length low={low} high={high} onChange={setLength} />
      </Popover>
      <Popover label="Shape" trigger={(p) => <Button {...p} icon="film" data-testid="startShape">{SHAPES.find((s) => s.value === aspect)!.label}</Button>}>
        <h2 className="type-control-label">What shape?</h2><Shape value={aspect} onChange={setAspect} />
      </Popover>
    </Composer>
    {!!events.length && <p className="note quiet" data-testid="briefHelp">{next(brief, notReady)}</p>}
  </div>
}

/** The same with a title and room to choose: File › New Film. */
export function NewProjectSheet({ onClose }: { onClose: () => void }) {
  const events = useEvents()
  const [title, setTitle] = useState(''), [brief, setBrief] = useState(''), [aspect, setAspect] = useState<Aspect>('wide'), [busy, setBusy] = useState(false)
  const { chosen, toggle, low, high, setLength, notReady } = useStart(events)
  const ok = !!title.trim() && !!chosen.length && !busy
  const make = async () => { if (!ok) return; setBusy(true); await start(title.trim(), chosen, brief, low, high, aspect); onClose() }
  return <Sheet open title="New film" width={680} onClose={onClose} onSubmit={make}
    actions={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!ok} title={!title.trim() ? 'Give the film a title first' : !chosen.length ? 'Pick at least one event' : undefined} data-testid="createProject" onClick={make}>Create film</Button></>}>
    <TextField label="Title" value={title} onChange={setTitle} placeholder="Tahoe 2026" autoFocus data-testid="projectTitle" />
    <div className="field"><span className="label">Events</span><div>{events.map((e) => <EventLine key={e.id} event={e} checked={chosen.includes(e.id)} onChange={(on) => toggle(e.id, on)} />)}</div></div>
    <TextArea label="What is this film about?" value={brief} onChange={setBrief} rows={3} data-testid="projectBrief" />
    <div className="field"><span className="label">Length</span><Length low={low} high={high} onChange={setLength} /></div>
    <div className="field"><span className="label">Shape</span><Shape value={aspect} onChange={setAspect} /></div>
    <p className="note quiet">{next(brief, notReady)}</p>
  </Sheet>
}

// MARK: shared by the library's pages

/** How far an event's analysis is, as a dot and words. */
export function Analysis({ event }: { event: FootageEvent }) {
  const job = useJob(event.job), coming = adding.use()[event.id]
  if (coming) return <Status dot="working">Adding {plural(coming, 'video')}…</Status>
  const [words, dot]: [string, Dot] = {
    ready: ['Ready', 'ready'], analysing: [`Analyzing ${Math.floor((job ? fraction(job) : 0) * 100)}%`, 'working'], scheduled: [`Tonight${job ? ` ${timeOfDay(job.not_before)}` : ''}`, 'working'], queued: ['Queued', 'working'],
    paused: ['Paused', 'idle'], failed: ['Needs attention', 'trouble'], not_analysed: ['Not analyzed', 'idle'],
  }[event.analysis] as [string, Dot]
  return <Status dot={dot}>{words}</Status>
}

/** Nothing in the library yet. */
export function FirstEvent() {
  return <div className="first"><Mark size={72} />
    <h1 className="type-question">Turn a folder of footage into a film</h1>
    <p className="muted" style={{ maxWidth: 460 }}>Add the footage from one trip, party or month. SimpleCut drafts the film; you review it.</p>
    <Button variant="primary" size="lg" data-testid="createFirstEvent" onClick={() => newEvent.set({ paths: [] })}>Create your first event</Button>
    <p className="note quiet">or drop a folder anywhere in this window</p>
    <p className="note quiet row"><Icon name="lock" size={16} />Footage and analysis stay on your own machines.</p>
  </div>
}
