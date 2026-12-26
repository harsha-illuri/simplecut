import { useEffect, useRef, useState } from 'react'
import { Button, EmptyState, Icon, IconButton, ListRow, Notice, Panel, RecordingLane, Select, TextField, UseLine } from '../components'
import type { Marker, MarkerResult, Recording, RecordingSegment, RecordingsTarget } from '../../shared/types'
import { ask, refresh, useApi } from '../app/api'
import { Video, type VideoControl } from '../app/Video'
import { chapterTitle, here, markerLabel, plural, reasonWords, timecode, wallClock } from '../app/words'

type Filter = 'all' | 'used' | 'unused' | 'marked'
type Undo = { does: 'added'; id: string } | { does: 'changed'; id: string; take: string; t_in: number; t_out: number; note: string } | { does: 'deleted'; take: string; t_in: number; t_out: number; note: string }
const UNDO = { added: 'Undo mark', changed: 'Undo marker change', deleted: 'Undo delete marker' }
const used = (r: Recording) => r.segments.some((s) => s.state === 'used')
const point = (m: Marker) => (m.take_out ?? 0) - (m.take_in ?? 0) < 0.05

/** An event's recordings: what the film made of each, and the person's own marks. A marked moment is always in the film. */
export function RecordingsWindow({ target }: { target: RecordingsTarget }) {
  const project = target.project, path = `events/${target.event}/recordings${project ? `?project=${project}` : ''}`
  const q = useApi<Recording[]>(path, { quiet: true }), all = q.data ?? []
  const [filter, setFilter] = useState<Filter>('all'), [chosen, setChosen] = useState(target.take), [flag, setFlag] = useState<string | null>(null), [now, setNow] = useState(target.time ?? 0)
  const [notice, setNotice] = useState<string | null>(null), [trouble, setTrouble] = useState<string | null>(null), [undos, setUndos] = useState<Undo[]>([])
  const video = useRef<VideoControl>(null), list = useRef<HTMLDivElement>(null)
  const rec = all.find((r) => r.id === chosen) ?? all[0], marker = all.flatMap((r) => r.markers).find((m) => m.id === flag), last = undos.at(-1)
  const shown = all.filter((r) => filter === 'used' ? used(r) : filter === 'unused' ? !used(r) : filter === 'marked' ? r.markers.length > 0 : true)
  const here_ = rec?.segments.find((s) => s.start <= now && now < s.end) ?? rec?.segments.findLast((s) => Math.abs(s.end - now) < 0.01)

  useEffect(() => { if (!notice) return; const t = setTimeout(() => setNotice(null), 5000); return () => clearTimeout(t) }, [notice])
  useEffect(() => { list.current?.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'center' }) }, [q.isSuccess])

  /** Do something, say what went wrong, and tell the film's own window what changed there. */
  const run = async (does: () => Promise<string | null | void>) => {
    try {
      const words = await does()
      setTrouble(null)
      if (project && words) void window.desktop.tellFilm(project, words)
    } catch (e) { setTrouble((e as Error).message) }
    await refresh()
  }
  const remember = (u: Undo) => setUndos((all) => [...all, u])
  const add = (body: object) => ask<MarkerResult>('POST', `events/${target.event}/markers`, { ...body, project })
  const mark = () => rec && run(async () => {
    video.current?.pause()
    const r = await add({ take: rec.id, t_in: Math.round((video.current?.at ?? now) * 100) / 100, note: '' })
    remember({ does: 'added', id: r.marker.id })
    setFlag(r.marker.id)
    setNotice(r.added ? `Added ${markerLabel(r.marker)} to this film` : r.error ? `Marked. It isn't in this film yet: ${r.error}` : 'Marked. Every film made from this event will include it.')
    return r.added ? `Added your marked moment ${r.marker.note ? markerLabel(r.marker) : ''}`.trim() : null
  })
  const update = (m: Marker, change: { t_in?: number; t_out?: number; note?: string }) => run(async () => {
    const r = await ask<MarkerResult>('PATCH', `markers/${m.id}`, { ...change, project })
    remember({ does: 'changed', id: m.id, take: m.take!, t_in: m.take_in!, t_out: m.take_out!, note: m.note })
    if (change.note !== undefined) return null
    setNotice(r.added ? `Moved ${markerLabel(r.marker)} in this film` : r.error)
    return r.added ? `Updated your marked moment ${r.marker.note ? markerLabel(r.marker) : ''}`.trim() : null
  })
  const erase = (id: string) => ask('DELETE', `markers/${id}${project ? `?project=${project}` : ''}`)
  const remove = (m: Marker) => run(async () => {
    await erase(m.id)
    if (m.take && m.take_in !== null && m.take_out !== null) remember({ does: 'deleted', take: m.take, t_in: m.take_in, t_out: m.take_out, note: m.note })
    setFlag(null)
    setNotice(project ? 'Deleted the marker. Clips made just for it left this film; other films keep theirs, unlocked.' : 'Deleted the marker. Its clips stay in your films, unlocked.')
  })
  const undo = () => { if (last) void run(async () => {
    setUndos((all) => all.slice(0, -1))
    setNotice(null)
    if (last.does === 'added') { await erase(last.id); if (flag === last.id) setFlag(null) }
    else { const { does, ...body } = last; if (does === 'deleted') setFlag((await add(body)).marker.id); else await ask('PATCH', `markers/${last.id}`, { ...body, project }) }
  }) }

  const keys = useRef<(e: KeyboardEvent) => void>(() => {})
  keys.current = (e) => {
    const on = e.target as HTMLElement, k = e.key.toLowerCase(), v = video.current
    if (e.defaultPrevented || on.matches('input:not([type=range]), textarea, select') || document.querySelector('.menu')) return
    const does = (f: () => void) => { e.preventDefault(); f() }
    if ((here.mac ? e.metaKey : e.ctrlKey) && k === 'z' && !e.shiftKey) { if (last) does(undo); return }
    if (e.metaKey || e.ctrlKey || e.altKey || !v) return
    const by = { arrowleft: -1, arrowright: 1 }[k]
    if (k === ' ' && !on.matches('button:not(.list-row)')) does(v.toggle)
    else if (k === 'm') does(() => { void mark() })
    else if (k === 'j') does(() => v.seek(v.at - 2))
    else if (k === 'k') does(v.pause)
    else if (k === 'l') does(v.faster)
    else if (by && !on.matches('[role=slider], input')) does(() => { v.pause(); v.seek(v.at + by / 30) })
  }
  useEffect(() => { const press = (e: KeyboardEvent) => keys.current(e); window.addEventListener('keydown', press); return () => window.removeEventListener('keydown', press) }, [])

  if (q.error) return <main className="recordings-empty"><EmptyState icon="warning" title="Couldn't read the recordings" action={<Button onClick={() => refresh()}>Try again</Button>}>{q.error.message}</EmptyState></main>
  return <main className="recordings dense">
    <Panel className="recordings-list"><Select label="Show" value={filter} data-testid="recordingsFilter" onChange={setFilter} options={[{ value: 'all', label: 'All' }, { value: 'used', label: project ? 'Used in this film' : 'Used in a film' }, { value: 'unused', label: 'Never used' }, { value: 'marked', label: 'With markers' }]} />
      <p className="note quiet">{plural(shown.length, 'recording')} · {plural(all.reduce((n, r) => n + r.markers.length, 0), 'marker')}</p>
      <div ref={list} className="side-scroll grow" role="listbox" aria-label="Recordings" data-testid="recordingsList">{shown.map((r) => <ListRow key={r.id} selected={r === rec} data-testid={`recording-${r.id}`} onClick={() => { if (r !== rec) { setChosen(r.id); setFlag(null); setNow(0) } }}>
        <span className="grow recording-words"><span className="row nowrap"><span className="type-control-label">{r.id}</span>{!!r.markers.length && <span className="row nowrap accent-text" style={{ gap: 4 }}><Icon name="flag" size={16} />{r.markers.length}<span className="visually-hidden"> marked</span></span>}<span className="grow" /><span className="quiet">{timecode(r.duration)}</span></span>
          <span className="note quiet clip-text">{[r.camera, r.created && wallClock(r.created)].filter(Boolean).join(' · ')}</span><UseLine length={Math.max(r.duration, 0.1)} parts={r.segments.filter((s) => s.state === 'used')} /></span></ListRow>)}</div></Panel>
    <div className="recordings-film">{trouble ? <Notice kind="error" actions={<Button size="sm" onClick={() => setTrouble(null)}>OK</Button>}>{trouble}</Notice> : notice && <Notice kind="success" data-testid="recordingsNotice">{notice}</Notice>}
      {rec ? <><Video key={rec.id} ref={video} path={rec.proxy} start={rec.id === target.take ? target.time : 0} scrub={false} fill onTime={setNow} />
        <div className="row nowrap"><IconButton icon="play" label="Play or pause (Space)" onClick={() => video.current?.toggle()} /><span className="time"><span data-testid="sourcePlayhead">{timecode(now)}</span><span className="quiet"> of {timecode(rec.duration)}</span></span><span className="grow" />
          <span className="note quiet">J K L play · ← → one frame · M marks</span><IconButton icon="undo" label={last ? UNDO[last.does] : 'Nothing to undo'} disabled={!last} data-testid="undoMarker" onClick={undo} /></div>
        <RecordingLane length={Math.max(rec.duration, 0.1)} now={now} selected={flag} data-testid="recordingTrack" parts={rec.segments.map((s) => ({ id: s.id, start: s.start, end: s.end, look: s.state, best: s.best, label: s.chapter ? chapterTitle(s.chapter) : undefined, title: stateWords(s) }))}
          flags={rec.markers.flatMap((m) => m.take_in === null || m.take_out === null ? [] : [{ id: m.id, start: m.take_in, end: m.take_out, label: `Marker ${markerLabel(m)} at ${timecode(m.take_in)}` }])}
          onSeek={(t) => video.current?.seek(t)} onSelect={setFlag} onMove={(id, edge, t) => { const m = rec.markers.find((x) => x.id === id); if (m) void update(m, edge === 'start' ? { t_in: t } : { t_out: t }) }} />
        <div className="row note quiet legend"><span><i className="part-used" />In the film</span><span><i className="part-unused" />Looked at, not used</span><span><i className="part-unusable" />Unusable</span><span><i className="legend-best" />The AI's best moment</span><span><Icon name="flag" size={16} />Your marker</span></div></>
        : q.isSuccess && <EmptyState icon="film" title="No recordings">Analyze this event to see its recordings here.</EmptyState>}</div>
    <Panel className="recordings-side"><div className="stack" ><div className="tall"><Button variant="primary" wide icon="flag" disabled={!rec} data-testid="markMoment" title={`M · ${project ? 'Goes into this film now. Other films from this event will ask about it.' : 'Marked moments are always in films made from this event.'}`} onClick={mark}>Mark this moment</Button></div>
      {marker ? <MarkerPane key={marker.id} marker={marker} update={update} remove={remove} /> : here_ && <SegmentPane segment={here_} />}</div></Panel>
  </main>
}

const stateWords = (s: RecordingSegment) => s.state === 'used' ? `In the film${s.chapter ? `, in ${chapterTitle(s.chapter)}` : ''}` : s.state === 'unusable' ? `Unusable: ${reasonWords(s.reason)}` : s.summary ?? 'Looked at, not used'

function MarkerPane({ marker: m, update, remove }: { marker: Marker; update: (m: Marker, change: { t_out?: number; note?: string }) => Promise<void>; remove: (m: Marker) => Promise<void> }) {
  const [note, setNote] = useState(m.note), a = m.take_in ?? 0, b = m.take_out ?? 0, save = () => { if (note.trim() !== m.note) void update(m, { note: note.trim() }) }
  return <section className="stack"><h2 className="type-control-label">Your marker</h2>
    <TextField label="What's this moment?" hideLabel placeholder="What's this moment?" value={note} data-testid="markerNote" onChange={setNote} onBlur={save} onKeyDown={(e) => { if (e.key === 'Enter') save() }} />
    <p className="muted time" title={point(m) ? 'The film shows a few seconds around it. Drag its edges to choose them.' : 'The film shows this range. Drag its edges to change it.'}>{point(m) ? `At ${timecode(a)}` : `${timecode(a)} – ${timecode(b)} · ${(b - a).toFixed(1)} s`}</p>
    <div className="row">{point(m) && <Button onClick={() => update(m, { t_out: a + 3 })}>Make it a range</Button>}<Button variant="danger" title="Its clips stay in your films, unlocked." data-testid="deleteMarker" onClick={() => remove(m)}>Delete marker</Button></div></section>
}

function SegmentPane({ segment: s }: { segment: RecordingSegment }) {
  return <section className="stack segment" style={{ gap: 'var(--space-2)' }} data-testid="segmentInfo"><h2 className="type-control-label">At the playhead</h2>
    <p className={s.state === 'used' ? 'accent-text' : 'muted'}>{s.state === 'used' ? `In the film${s.chapter ? ` · ${chapterTitle(s.chapter)}` : ''}` : s.state === 'unused' ? 'Looked at, not used' : `Unusable: ${reasonWords(s.reason)}`}</p>
    {s.summary && <p>{s.summary}</p>}{s.brief_fit !== null && <p className="note muted">Fits the brief: {s.brief_fit} of 5</p>}
    {!!s.people.length && <p className="note muted">People: {s.people.join(', ')}</p>}{!!s.sound.length && <p className="note muted">Sound: {s.sound.map((x) => x.replaceAll('_', ' ')).join(', ')}</p>}
    {s.state === 'unusable' && <p className="note quiet">A moment you mark here still goes in.</p>}</section>
}
