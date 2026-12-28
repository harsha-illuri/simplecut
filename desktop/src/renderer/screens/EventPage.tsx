import { useEffect, useState } from 'react'
import { Button, EmptyState, IconButton, menuAt, menuButton, Meter, Notice, SegmentedControl, Select, Status, type Step, StepStrip, TextArea, TextField, VideoCard } from '../components'
import { errorText, fraction, isActive } from '../../shared/jobs'
import type { EventFile, EventFiles, EventRecording, FootageEvent, Project } from '../../shared/types'
import { act, cancel, frame, resume, useData, useJob, useProjects, useSummary } from '../app/api'
import { adding as addingNow, confirm, droppedOnEvent, go, openProject, openRecordings } from '../app/state'
import { baseName, bytes, dayRange, here, KINDS, minutes, plural, reasonWords, timecode, wallClock } from '../app/words'
import { analyze, analyzeItems, Controls, deleteEvent } from './Events'
import { AddFootageSheet } from './Footage'
import { Analysis } from './Home'
import { EventLutsSheet, LutNotices, lutItems, useEventLuts, useLuts } from './Luts'
import { NamePeopleSheet } from './People'
import { RunPanel } from './Run'

/** One event: its name, kind and note, and every video in it with how far its analysis is and what the films use. */
export function EventPage({ event: e }: { event: FootageEvent }) {
  const s = useSummary(e.id), files = useData<EventFiles>(`events/${e.id}/files`), projects = useProjects(), coming = addingNow.use()[e.id]
  const job = useJob(e.job), dropped = droppedOnEvent.use(), luts = useEventLuts(e), [coloring, setColoring] = useState(false)
  const [name, setName] = useState(e.name), [note, setNote] = useState(e.note), [adding, setAdding] = useState(false), [naming, setNaming] = useState(false)
  useEffect(() => { setName(e.name) }, [e.name])
  const change = (body: object) => act('PATCH', `events/${e.id}`, body)
  const saveName = () => { const t = name.trim(); if (!t) setName(e.name); else if (t !== e.name) void change({ name: t }) }
  const facts = [dayRange(s.dates), s.minutes !== undefined ? minutes(s.minutes) : null, s.recordings !== undefined ? plural(s.recordings, 'recording') : null].filter(Boolean).join(' · ')
  const used = s.used_by ?? [], offline = files?.offline_sources ?? [], shown = job && ['running', 'paused', 'failed'].includes(job.state)
  const remove = async (v: VideoTile) => {
    const copied = !!e.copies && v.files.some((f) => f.path.startsWith(e.copies!))
    if (!await confirm({ title: `Remove “${v.name}” from this event?`, action: 'Remove video', danger: true, note: `What the analysis found in it goes too. ${copied ? `The library's copy goes to the ${here.trash}.` : 'The file stays where it is.'}` })) return
    const gone = await act<{ copies: string[] }>('POST', `events/${e.id}/files/remove`, { paths: v.files.map((f) => f.path) })
    if (gone?.data.copies.length) await window.desktop.trash(gone.data.copies)
  }
  return <div className="page">
    <header className="row nowrap"><IconButton icon="back" label={`Back to Footage (${here.key('[')})`} data-testid="backToEvents" onClick={() => go({ event: null })} />
      <div className="grow title-field"><TextField label="Event name" hideLabel value={name} onChange={setName} title="Click to rename" data-testid="eventTitle" onBlur={saveName} onKeyDown={(k) => { if (k.key === 'Enter') k.currentTarget.blur() }} />
        <p className="muted" data-testid="eventFacts" title={[s.cameras?.join(', '), s.segments !== undefined ? `${s.segments} segments, ${s.strong ?? 0} strong, ${s.unusable ?? 0} unusable` : null].filter(Boolean).join(' · ')}>{facts}</p></div>
      <Select label="Kind" value={e.kind} options={KINDS} onChange={(kind) => change({ kind })} data-testid="eventKindPicker" /></header>
    <div className="event-note"><TextArea label="Note" hideLabel rows={2} value={note} onChange={setNote} placeholder="Add a note: who was there, what it was for…" data-testid="eventNote" onBlur={() => { if (note !== e.note) void change({ note }) }} /></div>
    <div className="row">
      {e.analysis === 'not_analysed' || e.analysis === 'failed' ? <Button variant={shown ? 'neutral' : 'primary'} disabled={!e.sources} data-testid="eventAnalyze" {...menuButton('Analyze', analyzeItems(e, !!shown))}>{shown ? 'Analyze again' : 'Analyze'}</Button>
        : e.analysis === 'ready' ? <Button variant="primary" title="Every recording, what your films use from it, and moments you marked" data-testid="eventRecordings" onClick={() => openRecordings({ event: e.id })}>Recordings and markers</Button>
          : !shown && <>{!coming && <Analysis event={e} />}<Controls event={e} /></>}
      <Button icon="plus" data-testid="eventAddFootage" onClick={() => setAdding(true)}>Add videos…</Button>
      {!!s.new_people && <Button icon="person" data-testid="eventNamePeople" onClick={() => setNaming(true)}>Name {plural(s.new_people, 'person', 'people')}…</Button>}
      <span className="grow" />
      {!!used.length && <Button variant="ghost" icon="film" {...menuButton('Films', used.map((p) => ({ label: p.title, onSelect: () => { const q = projects.find((x) => x.id === p.id); if (q) openProject(q) } })))}>In {plural(used.length, 'film')}</Button>}
      <IconButton icon="more" label="More" title={used.length ? "More. Films use this event, so it can't be deleted." : 'More'} data-testid="eventMore" {...menuButton('More', [
        ...(e.analysis === 'ready' ? [...analyzeItems(e, true, false), null] : []), { label: 'Camera LUTs…', icon: 'contrast', disabled: !e.sources, 'data-testid': 'eventLuts', onSelect: () => setColoring(true) }, null, { label: 'Delete event…', danger: true, disabled: !!used.length, onSelect: () => deleteEvent(e) }])} />
    </div>
    {!!coming && <div role="status" data-testid="addingVideos"><Analysis event={e} /></div>}
    <Copying event={e} /><LutNotices event={e} luts={luts} onOpen={() => setColoring(true)} />
    {shown && <RunPanel event={e} />}
    {!!offline.length && <Notice kind="warning">{offline.length === 1 ? `“${baseName(offline[0]!.path)}” is offline. Connect its drive, or put it back where it was.` : `${offline.length} videos or folders are offline. Connect their drive, or put them back where they were.`}</Notice>}
    {files && <RecordingsGrid event={e} files={files} remove={remove} />}
    {(adding || !!dropped.length) && <AddFootageSheet event={e} dropped={dropped.length ? dropped : undefined} onClose={() => { setAdding(false); droppedOnEvent.set([]) }} />}
    {coloring && <EventLutsSheet event={e} luts={luts} onClose={() => setColoring(false)} />}
    {naming && <NamePeopleSheet event={e} onClose={() => setNaming(false)} />}
  </div>
}

function Copying({ event }: { event: FootageEvent }) {
  const job = useJob(event.copy_job)
  if (job?.state === 'failed') return <Notice kind="error" actions={<><Button size="sm" onClick={() => resume(job)}>Retry</Button><Button size="sm" title="Stop copying. Videos not copied yet are used where they are." onClick={() => cancel(job)}>Use the rest in place</Button></>}>Copying stopped. {errorText(job)}</Notice>
  if (!job || !isActive(job)) return null
  const st = job.stages[0]
  return <div className="row" data-testid="copyProgress"><span className="type-control-label">Copying into the library</span><div style={{ width: 260 }}><Meter label="Copying into the library" value={fraction(job) * 100} /></div>
    {st?.total != null && <span className="note muted time">{bytes((st.done ?? 0) * 1e6)} of {bytes(st.total * 1e6)}</span>}<span className="grow" />
    <Button size="sm" title="Videos not copied yet are used where they are." onClick={() => cancel(job)}>Stop copying</Button></div>
}

// MARK: every video as a tile

interface VideoTile { id: string; name: string; files: EventFile[]; recording?: EventRecording }

const reasons = (r: EventRecording): string => {
  const counts = new Map<string, number>()
  for (const p of r.problems) counts.set(reasonWords(p.reason), (counts.get(reasonWords(p.reason)) ?? 0) + 1)
  return [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([w]) => w).join(', ')
}

/** Only what the symbols don't already say: what went wrong, and why. */
function message({ files, recording: r }: VideoTile): [string, 'trouble' | 'attention' | 'idle'] | null {
  if (files.some((f) => !f.online)) return ['Offline', 'trouble']
  if (files.some((f) => f.unreadable)) return ["Can't be read: damaged, or not a video", 'trouble']
  if (files.some((f) => f.copying)) return ['Waiting to be copied', 'idle']
  if (!r) return null
  if (r.segments > 0 && r.unusable === r.segments) return [`Unusable: ${reasons(r)}`, 'trouble']
  if (r.steps.described === 'failed') return [`Not all described: ${r.error ?? "the AI didn't answer"}`, 'attention']
  return r.unusable > 0 ? [`${r.unusable} of ${r.segments} parts left out: ${reasons(r)}`, 'idle'] : null
}

const STEPS = [['preview', 'Preview', 'play'], ['shots', 'Shots', 'shots'], ['sound', 'Sound', 'sound'], ['faces', 'Faces', 'person'], ['described', 'Description', 'describe']] as const

export function RecordingsGrid({ event, files, project, remove }: { event: FootageEvent; files: EventFiles; project?: Project; remove?: (v: VideoTile) => void }) {
  const luts = useEventLuts(event), allLuts = useLuts(), coming = addingNow.use()[event.id]
  const [filter, setFilter] = useState<'all' | 'used' | 'unused'>('all'), [search, setSearch] = useState('')
  const tiles: VideoTile[] = [...files.recordings.map((r) => ({ id: r.id, name: r.files[0]?.name ?? r.id, files: r.files, recording: r })), ...(project ? [] : files.new_files.map((f) => ({ id: f.path, name: f.name, files: [f] })))]
  const fresh = files.new_files.filter((f) => !f.unreadable && f.online), has = (s?: string | null) => !!s?.toLowerCase().includes(search.trim().toLowerCase())
  const shown = tiles.filter((v) => {
    const films = v.recording?.films ?? [], used = project ? films.includes(project.title) : !!films.length
    return (filter === 'all' || (filter === 'used') === used) && (!search.trim() || v.files.some((f) => has(f.name)) || has(v.recording?.camera))
  })
  const open = (v: VideoTile) => {
    if (event.analysis === 'ready' && v.recording) openRecordings({ event: event.id, project: project?.id, take: v.recording.id, time: 0 })
  }
  const show = (v: VideoTile) => { const f = v.files.find((x) => x.online); if (f) void window.desktop.show(f.path) }
  return <section className="stack"><div className="row"><h2 className="type-panel-title">Videos</h2><span className="quiet">{shown.length === tiles.length ? tiles.length : `${shown.length} of ${tiles.length}`}</span>
    {!project && event.analysis === 'ready' && !!fresh.length && <Button size="sm" title="Added after the last analysis. Films can use them once they're analyzed." data-testid="analyzeNew" onClick={() => analyze(event, 'now')}>Analyze {fresh.length} new</Button>}
    <span className="grow" />
    {!!tiles.length && <><SegmentedControl label="Show" value={filter} onChange={setFilter} options={[{ value: 'all', label: 'All' }, { value: 'used', label: project ? 'In this film' : 'In a film' }, { value: 'unused', label: project ? 'Not in this film' : 'Not in a film' }]} />
      <div style={{ width: 220 }}><TextField label="Find a file" hideLabel icon="search" placeholder="Find a file" value={search} onChange={setSearch} data-testid="findRecording" /></div></>}</div>
    {!tiles.length ? project ? <p className="quiet">No videos in this event.</p> : <EmptyState icon="film" title={coming ? 'Adding your videos' : 'No videos yet'}>{coming ? 'They show up here in a moment.' : 'Drop a folder or videos here, or use Add videos.'}</EmptyState>
      : <div className="videos" data-testid="recordingsGrid">{shown.map((v) => {
        const r = v.recording, said = message(v), films = (r?.films ?? []).filter((f) => !project || f === project.title)
        const note = r ? [r.camera, r.created ? wallClock(r.created) : null, r.orientation === 'portrait' ? 'Portrait' : null, r.files.length > 1 ? `${r.files.length} files joined` : null].filter(Boolean).join(' · ') : v.files[0]?.bytes ? bytes(v.files[0].bytes) : ''
        const steps: Step[] = STEPS.flatMap(([k, n, icon]) => { const st = r?.steps[k] ?? 'waiting'; return st === 'off' ? [] : [{ name: n, icon, state: st, words: k === 'described' && st === 'working' ? `${r!.described} of ${r!.to_describe} parts` : undefined }] })
        const original = v.files.find((f) => f.online)?.path
        return <VideoCard key={v.id} image={frame(r?.proxy ?? original, r ? r.duration / 2 : 1, 420)} name={v.name} note={note} time={r ? timecode(r.duration) : undefined} title={v.files.map((f) => f.path).join('\n')}
          badge={films.length ? project ? 'In this film' : `In ${films.join(', ')}` : undefined} data-testid={r ? `recordingTile-${r.id}` : `newVideo-${v.name}`} onOpen={() => open(v)}
          onContextMenu={(m) => menuAt(m, v.name, [{ label: 'Open in recordings', disabled: event.analysis !== 'ready' || !r, onSelect: () => open(v) }, { label: `Show in ${here.files}`, disabled: !original, onSelect: () => show(v) },
            ...(project ? [] : lutItems(event, luts, allLuts, v.files.map((f) => f.path))), ...(remove ? [null, { label: 'Remove from event…', danger: true, disabled: !!r?.films.length || event.analysis === 'analysing', onSelect: () => remove(v) }] : [])])}>
          <span data-testid="videoSteps"><StepStrip steps={steps} /></span>
          {said && <span className="wrap" data-testid="videoMessage" title={r?.problems.map((p) => `${timecode(p.start)}–${timecode(p.end)}: ${reasonWords(p.reason)}`).join('\n')}><Status dot={said[1]}>{said[0]}</Status></span>}
        </VideoCard>
      })}</div>}
  </section>
}
