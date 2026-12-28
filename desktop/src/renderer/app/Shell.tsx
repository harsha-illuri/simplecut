import { type DragEvent, useEffect } from 'react'
import { Button, EmptyState, Mark, NavItem, ProgressRing } from '../components'
import { type IconName } from '../design/icons'
import { EventPage } from '../screens/EventPage'
import { Events } from '../screens/Events'
import { NewEventSheet } from '../screens/Footage'
import { Home, NewProjectSheet, FirstEvent } from '../screens/Home'
import { Music } from '../screens/Music'
import { People } from '../screens/People'
import { ProjectWindow } from '../screens/Project'
import { engine, useApi, useEvents, usePeople, useProjects, useSettings, useTracks } from './api'
import type { FootageEvent, Project } from '../../shared/types'
import { Welcome } from '../screens/Welcome'
import { useNewPeople } from './library'
import { droppedOnEvent, go, newEvent, newProject, openSettings, place, type Section, welcome, welcomed } from './state'
import { checkForUpdates, UpdateLine, UpdateSheet } from './Updates'
import { HomePanel } from './Work'
import { here } from './words'

/** The main window: the library, or the film that's open. */
export function Main() {
  const state = engine.use(), at = place.use()
  const projects = useProjects(), asked = welcome.use(), seen = welcomed.use()
  // Undefined until the engine has said what's in the library.
  const events = useApi<FootageEvent[]>('events'), films = useApi<Project[]>('projects'), empty = !!events.data && !!films.data && !events.data.length && !films.data.length
  useEffect(() => window.desktop.on('menu', (command) => { if (document.querySelector('dialog[open]')) return; if (command === 'welcome') welcome.set(true); if (command === 'updates') void checkForUpdates() }), [])
  if (state.phase !== 'connected') return <Waiting />
  if (!seen && (events.isPending || films.isPending)) return <Waiting />  // the library mustn't show for a moment before the introduction
  if (asked || (!seen && empty)) return <><Welcome /><UpdateSheet /></>
  const project = projects.find((p) => p.id === at.project)
  return <>{project ? <ProjectWindow key={project.id} project={project} /> : <Library />}<UpdateSheet /></>
}

function Waiting() {
  const state = engine.use()
  return <main className="waiting" data-testid={state.phase === 'failed' ? 'engineFailed' : 'connecting'}><div className="drag-strip" />
    {state.phase === 'failed'
      ? <EmptyState icon="warning" title="SimpleCut couldn't start" action={<div className="row"><Button variant="primary" onClick={() => window.desktop.restartEngine()}>Try again</Button><Button onClick={() => openSettings('advanced')}>Settings…</Button></div>}>{state.message}</EmptyState>
      : <div className="stack" style={{ alignItems: 'center' }}><ProgressRing label="Starting SimpleCut" value={25} size={40} /><p className="muted">Starting SimpleCut…</p></div>}
  </main>
}

const PLACES: { id: Section; label: string; icon: IconName }[] = [
  { id: 'projects', label: 'Films', icon: 'film' }, { id: 'events', label: 'Footage', icon: 'folder' }, { id: 'people', label: 'People', icon: 'person' }, { id: 'music', label: 'Music', icon: 'music' }]

function Library() {
  const at = place.use(), events = useEvents(), projects = useProjects(), people = usePeople(), tracks = useTracks()
  const making = newEvent.use(), project = newProject.use()
  const faces = useSettings()?.faces.enabled ?? true
  const toName = useNewPeople().reduce((n, e) => n + e.count, 0)
  const section = at.section === 'people' && !faces ? 'projects' : at.section
  const event = section === 'events' ? events.find((e) => e.id === at.event) : undefined
  const count = { projects: projects.length, events: events.length, people: toName ? `${toName} new` : people.length, music: tracks.length }

  const drop = (e: DragEvent) => {
    e.preventDefault()
    const paths = [...e.dataTransfer.files].map(window.desktop.pathOf).filter(Boolean)
    if (!paths.length || section === 'music' || document.querySelector('dialog[open]')) return
    if (event) droppedOnEvent.set(paths); else newEvent.set({ paths })
  }
  useEffect(() => window.desktop.on('menu', (command) => {
    if (document.querySelector('dialog[open]')) return
    if (command === 'new-event') newEvent.set({ paths: [] })
    if (command === 'new-project' && events.length) newProject.set(true)
    if (command === 'back') go({ event: null })
  }), [events.length])

  return <div className="library" onDragOver={(e) => e.preventDefault()} onDrop={drop}>
    <nav className="sidebar" aria-label="Library">
      <div className="logo"><Mark />SimpleCut</div>
      <div className="stack" style={{ gap: 'var(--space-1)' }}>
        {PLACES.filter((p) => p.id !== 'people' || faces).map((p) => <NavItem key={p.id} icon={p.icon} current={section === p.id} count={count[p.id] || undefined} data-testid={`section-${p.id}`}
          onClick={() => go({ section: p.id, event: null })}>{p.label}</NavItem>)}
      </div>
      <span className="grow" />
      <UpdateLine />
      <HomePanel />
      <NavItem icon="gear" title={`Settings (${here.key(',')})`} data-testid="sidebarSettings" onClick={() => openSettings()}>Settings</NavItem>
    </nav>
    <main className="library-main"><div className="drag-strip" />
      {!events.length && (section === 'projects' || section === 'events') ? <FirstEvent />
        : section === 'projects' ? <Home /> : section === 'events' ? event ? <EventPage key={event.id} event={event} /> : <Events /> : section === 'people' ? <People /> : <Music />}
    </main>
    {making && <NewEventSheet dropped={making.paths} onClose={() => newEvent.set(null)} />}
    {project && <NewProjectSheet onClose={() => newProject.set(false)} />}
  </div>
}
