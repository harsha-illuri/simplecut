import { useState } from 'react'
import { Button, ListRow, menuAt, menuButton, type MenuEntry, More, Panel, Picture } from '../components'
import { isActive } from '../../shared/jobs'
import type { EventFiles, FootageEvent } from '../../shared/types'
import { act, cancel, frame, pause, resume, useData, useEvents, useJob, useProjects, useSettings, useSummary } from '../app/api'
import { confirm, go, newEvent, openProject } from '../app/state'
import { dayLabel, dayRange, here, kindLabel, minutes, plural } from '../app/words'
import { AddFootageSheet } from './Footage'
import { Analysis } from './Home'
import { NamePeopleSheet } from './People'

export const openRecordings = (event: FootageEvent): void => { void window.desktop.openRecordings({ event: event.id }, `Recordings — ${event.name}`) }
export const analyze = (event: FootageEvent, when: 'now' | 'tonight') => act('POST', `events/${event.id}/analyze`, { when })

export async function deleteEvent(e: FootageEvent): Promise<void> {
  const yes = await confirm({
    title: `Delete “${e.name}”?`, action: 'Delete event', danger: true, id: 'confirmDeleteEvent',
    note: e.copies ? `Its analysis is removed, and the library's copies of its videos go to the ${here.trash}. The originals stay where they are.` : 'Its analysis is removed from the library. Your video files stay where they are.',
  })
  if (!yes || !await act('DELETE', `events/${e.id}`)) return
  if (e.copies) await window.desktop.trash([e.copies])
  go({ event: null })
}

/** Footage grouped once per occasion; analysis lives here and every film reuses it. */
export function Events() {
  const events = useEvents()
  const [chosen, choose] = useState<string | null>(null)
  const event = events.find((e) => e.id === chosen) ?? events[0]
  return <div className="beside">
    <div className="page grow">
      <header className="row between"><h1 className="type-screen-title" title="Footage grouped once per occasion. Analysis lives here and every film reuses it.">Footage</h1>
        <Button icon="plus" data-testid="newEvent" onClick={() => newEvent.set({ paths: [] })}>New event</Button></header>
      <div>
        <div className="event-row event-head note quiet" aria-hidden><span>Event</span><span>Dates</span><span className="end">Footage</span><span>Analysis</span></div>
        <div role="listbox" aria-label="Events">{events.map((e) => <Row key={e.id} event={e} selected={e.id === event?.id} choose={() => choose(e.id)} />)}</div>
      </div>
    </div>
    {event && <aside className="side"><Inspector key={event.id} event={event} /></aside>}
  </div>
}

function Row({ event: e, selected, choose }: { event: FootageEvent; selected: boolean; choose: () => void }) {
  const s = useSummary(e.id), open = () => go({ event: e.id })
  return <ListRow selected={selected} data-testid={`event-${e.name}`} data-analysis={e.analysis} title="Double-click to open the event: every video in it" onClick={choose} onDoubleClick={open}
    onContextMenu={(m) => { choose(); menuAt(m, e.name, [{ label: 'Open event', onSelect: open }, { label: 'Recordings…', disabled: e.analysis !== 'ready', onSelect: () => openRecordings(e) }, null, { label: 'Delete event…', danger: true, disabled: !!s.used_by?.length, onSelect: () => deleteEvent(e) }]) }}>
    <span className="event-row"><span className="event-name"><span className="thumb"><Picture src={frame(s.poster?.proxy, s.poster?.at, 240)} /></span><span className="grow"><span className="type-control-label two-lines">{e.name}</span>
      <span className="note quiet clip-text block">{[kindLabel(e.kind), s.cameras?.join(', ')].filter(Boolean).join(' · ')}</span></span></span>
      <span className="muted">{dayRange(s.dates) ?? '—'}</span>
      <span className="end"><span className="block">{s.minutes !== undefined ? minutes(s.minutes) : '—'}</span><span className="note quiet block">{plural(s.recordings ?? e.sources, s.recordings !== undefined ? 'recording' : 'video')}</span></span>
      <Analysis event={e} /></span>
  </ListRow>
}

export const analyzeItems = (e: FootageEvent, again: boolean, ids = true): MenuEntry[] => [
  { label: again ? 'Analyze again now' : 'Now', onSelect: () => analyze(e, 'now'), 'data-testid': ids ? 'startNow' : undefined }, { label: again ? 'Analyze again tonight' : 'Tonight', onSelect: () => analyze(e, 'tonight'), 'data-testid': ids ? 'startTonight' : undefined }]

function Inspector({ event: e }: { event: FootageEvent }) {
  const s = useSummary(e.id), projects = useProjects(), files = useData<EventFiles>(`events/${e.id}/files`)
  const faces = useSettings()?.faces.enabled ?? true
  const [adding, setAdding] = useState(false), [naming, setNaming] = useState(false)
  const count = files ? files.recordings.reduce((n, r) => n + r.files.length, 0) + files.new_files.length : undefined
  const facts: [string, string][] = [['Segments', s.segments !== undefined ? `${s.segments} · ${s.strong ?? 0} strong` : '—'], ['Unusable', String(s.unusable ?? '—')], ['Cameras', String(s.cameras?.length ?? '—')], ['Videos', String(count ?? '—')]]
  const days = Object.entries(s.per_day ?? {}).sort(([a], [b]) => a < b ? -1 : 1).map(([d, m]): [string, string] => [dayLabel(d), minutes(m)]), some = days.length > 7 ? 5 : 7
  return <Panel title={e.name} note={[kindLabel(e.kind), dayRange(s.dates), e.note].filter(Boolean).join(' · ')}>
    <div className="row"><Button variant="primary" size="sm" title="See every video and how far its analysis is, rename the event" data-testid="openEvent" onClick={() => go({ event: e.id })}>Open event</Button>
      <Button size="sm" disabled={e.analysis !== 'ready'} title={e.analysis === 'ready' ? 'Every recording, what your films use from it, and your marked moments' : 'Available after analysis'} data-testid="openRecordings" onClick={() => openRecordings(e)}>Recordings</Button></div>
    {!!days.length && <Panel nested title="Footage per day"><Facts rows={days.slice(0, some)} />{days.length > some && <More label={`${days.length - some} more days`}><Facts rows={days.slice(some)} /></More>}</Panel>}
    <Panel nested><Facts rows={facts} /></Panel>
    {faces && (s.people || s.new_people !== undefined) && <Panel nested title="People">
      <p className="muted">{s.people?.length ? s.people.join(', ') : 'Nobody named yet'}</p>
      {!!s.new_people && <div><Button size="sm" data-testid="namePeople" onClick={() => setNaming(true)}>Name {s.new_people} new {s.new_people === 1 ? 'person' : 'people'}…</Button></div>}
    </Panel>}
    {!!s.used_by?.length && <Panel nested title="Used by">{s.used_by.map((p) => <div key={p.id}><Button size="sm" variant="ghost" flush icon="film" title={p.title} onClick={() => { const q = projects.find((x) => x.id === p.id); if (q) openProject(q) }}>{p.title}</Button></div>)}</Panel>}
    <div className="row">
      <Button size="sm" icon="plus" data-testid="addFootage" onClick={() => setAdding(true)}>Add videos…</Button>
      {(e.analysis === 'not_analysed' || e.analysis === 'ready') && <Button size="sm" icon="suggest" disabled={!e.sources} data-testid="analyzeMenu" {...menuButton('Analyze', analyzeItems(e, false))}>{e.analysis === 'ready' ? 'Analyze again' : 'Analyze'}</Button>}
      <Controls event={e} />
    </div>
    {adding && <AddFootageSheet event={e} onClose={() => setAdding(false)} />}
    {naming && <NamePeopleSheet event={e} onClose={() => setNaming(false)} />}
  </Panel>
}

export function Facts({ rows }: { rows: [string, string][] }) {
  return <dl className="facts">{rows.map(([k, v]) => <div key={k}><dt className="quiet">{k}</dt><dd>{v}</dd></div>)}</dl>
}

/** Pause, resume or cancel an event's analysis. */
export function Controls({ event }: { event: FootageEvent }) {
  const job = useJob(event.job)
  if (!job || !(isActive(job) || job.state === 'failed')) return null
  return <>
    {job.state === 'running' && <Button size="sm" icon="pause" data-testid="pause" onClick={() => pause(job)}>Pause</Button>}
    {(job.state === 'paused' || job.state === 'failed') && <Button size="sm" icon="play" data-testid="resume" variant={job.state === 'failed' ? 'primary' : 'neutral'} onClick={() => resume(job)}>{job.state === 'failed' ? 'Try again' : 'Resume'}</Button>}
    <Button size="sm" data-testid="cancel" onClick={() => cancel(job)}>Cancel</Button>
  </>
}
