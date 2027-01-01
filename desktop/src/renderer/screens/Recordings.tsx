import { useEffect, useRef, useState } from 'react'
import { Button, EmptyState, Icon, IconButton, ListRow, menuAt, menuButton, type MenuEntry, Notice, Overlay, Panel, RecordingLane, SegmentedControl, Select, TextField, UseLine } from '../components'
import type { ClipColor, Edit, Framing, Marker, MarkerResult, Plan, Project, Recording, RecordingEdits, RecordingSegment, RecordingsTarget, Take } from '../../shared/types'
import { ask, filmNotice, refresh, useApi, useData, useEvents, useProjects } from '../app/api'
import { lookOf, ownFrame } from '../app/film'
import { signal } from '../app/signal'
import { openRecordings } from '../app/state'
import { Video, type VideoControl, zoomToFill } from '../app/Video'
import { chapterTitle, here, markerLabel, plural, reasonWords, timecode, wallClock } from '../app/words'
import { ColorControls, FrameControls, type Tried } from './ClipTabs'
import { CameraLut } from './Luts'

type Filter = 'all' | 'used' | 'unused' | 'marked'
type Tab = 'moment' | 'color' | 'frame'
const tabNow = signal<Tab>('moment')
/** A recording's color and framing, ready to paste on others. */
const copied = signal<Required<RecordingEdits> | null>(null)
const edited = (e: RecordingEdits | undefined) => !!e && (!!lookOf(e.color) || !!Object.keys(e.frame ?? {}).length)
type PutBack = Extract<Edit, { op: 'put_back' }>
type Undo = { does: 'edited'; back: PutBack } |  { does: 'added'; id: string } | { does: 'changed'; id: string; take: string; t_in: number; t_out: number; note: string } | { does: 'deleted'; take: string; t_in: number; t_out: number; note: string }
const UNDO = { edited: 'Undo edit', added: 'Undo mark', changed: 'Undo marker change', deleted: 'Undo delete marker' }
const used = (r: Recording) => r.segments.some((s) => s.state === 'used')
const point = (m: Marker) => (m.take_out ?? 0) - (m.take_in ?? 0) < 0.05

/** An event's recordings, over the app: what the film made of each, the person's own marks, and the color and framing
 * every clip from a recording gets. A marked moment is always in the film. */
export function RecordingsView({ target, onClose }: { target: RecordingsTarget; onClose: () => void }) {
  const film = useProjects().find((p) => p.id === target.project), event = useEvents().find((e) => e.id === target.event)
  return <Overlay title={`Recordings — ${film?.title ?? event?.name ?? ''}`} className="recordings-overlay" data-testid="recordings" onClose={onClose}><Recordings target={target} /></Overlay>
}

function Recordings({ target }: { target: RecordingsTarget }) {
  const project = target.project, aspect = useProjects().find((p) => p.id === project)?.aspect ?? 'wide', path = `events/${target.event}/recordings${project ? `?project=${project}` : ''}`
  const q = useApi<Recording[]>(path, { quiet: true }), all = q.data ?? []
  const [filter, setFilter] = useState<Filter>('all'), [chosen, setChosen] = useState(target.take), [flag, setFlag] = useState<string | null>(null), [now, setNow] = useState(target.time ?? 0)
  const [notice, setNotice] = useState<string | null>(null), [trouble, setTrouble] = useState<string | null>(null), [undos, setUndos] = useState<Undo[]>([])
  const root = useRef<HTMLElement>(null), video = useRef<VideoControl>(null), list = useRef<HTMLDivElement>(null)
  const rec = all.find((r) => r.id === chosen) ?? all[0], marker = all.flatMap((r) => r.markers).find((m) => m.id === flag), last = undos.at(-1)
  const shown = all.filter((r) => filter === 'used' ? used(r) : filter === 'unused' ? !used(r) : filter === 'marked' ? r.markers.length > 0 : true)
  const here_ = rec?.segments.find((s) => s.start <= now && now < s.end) ?? rec?.segments.findLast((s) => Math.abs(s.end - now) < 0.01)

  useEffect(() => { if (!notice) return; const t = setTimeout(() => setNotice(null), 5000); return () => clearTimeout(t) }, [notice])
  useEffect(() => { list.current?.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'center' }) }, [q.isSuccess])

  const plan = useData<Plan | null>(project ? `projects/${project}/plan` : null), takes = useData<Take[]>(project ? `projects/${project}/takes` : null), tab = tabNow.use(), copy = copied.use()
  const [tried, setTried] = useState<{ take: string; does: Tried } | null>(null), [size, setSize] = useState<[number, number] | null>(null)
  /** The film's own name for a recording. */
  const inFilm = (r: Recording | undefined) => r && takes?.find((t) => t.event === target.event && (t.event_take ?? t.id) === r.id)?.id
  const editsOf = (r: Recording | undefined): RecordingEdits => { const e = plan?.recordings?.[inFilm(r) ?? '']; return { color: e?.color, frame: ownFrame(e?.frame, aspect) } }
  const its = editsOf(rec), saving = useRef<Promise<void>>(Promise.resolve()), trial = tried && tried.take === rec?.id ? tried.does : null
  const mine = its.frame, view = trial?.view ?? mine, drawn = { aspect, look: trial && 'look' in trial ? trial.look : lookOf(its.color), view: view ?? (tab === 'frame' && plan ? {} : undefined) }

  /** Do something, say what went wrong, and leave word for the film's page of what changed there. */
  const run = async (does: () => Promise<string | null | void>) => {
    try {
      const words = await does()
      setTrouble(null)
      if (project && words) filmNotice.set({ project, notice: words })
    } catch (e) { setTrouble((e as Error).message) }
    await refresh()
  }
  const remember = (u: Undo) => setUndos((all) => [...all, u])
  /** Give recordings a color or a framing, one change after another. What their clips had is kept, to put back. */
  const give = (to: Recording[], body: { color?: ClipColor; frame?: Framing; auto?: boolean }, words?: string): Promise<void> => {
    const next = saving.current.then(() => run(async () => {
      const ids = to.flatMap((r) => inFilm(r) ?? []), had = await ask<Plan>('GET', `projects/${project}/plan`)
      await ask('POST', `projects/${project}/plan/edit`, { op: 'recording', takes: ids, ...body } satisfies Edit)
      remember({ does: 'edited', back: { op: 'put_back', recordings: Object.fromEntries(ids.map((t) => [t, had.recordings?.[t] ?? null])),
        clips: had.chapters.flatMap((c) => c.slots).filter((s) => ids.includes(s.take)).map((s) => ({ shot: s.shot, in: s.in, color: s.color, frame: s.frame })) } })
      if (words) setNotice(words)
    }))
    saving.current = next
    return next.then(() => { if (saving.current === next) setTried(null) })
  }
  const copyFrom = (r: Recording) => { const { color = {}, frame = {} } = editsOf(r), { auto: _, ...values } = color; copied.set({ color: values, frame }); setNotice(`Copied the edits of ${r.id}`) }
  const pasteOn = (r: Recording) => { if (copy && inFilm(r)) void give([r], { ...copy, frame: ownFrame(copy.frame, aspect) ?? {} }, `Pasted the edits on ${r.id}`) }
  /** The same edits on many at once. */
  const useFor = (r: Recording): MenuEntry[] => {
    const { color = {}, frame = {} } = editsOf(r), { auto: _, ...values } = color, others = all.filter((x) => x !== r && inFilm(x)), same = others.filter((x) => r.camera && x.camera === r.camera)
    const on = (to: Recording[], label: string) => ({ label, disabled: !to.length, onSelect: () => void give(to, { color: values, frame }, `Used the edits of ${r.id} on ${plural(to.length, 'recording')}`) })
    return [...(r.camera ? [on(same, `All recordings from ${r.camera}`)] : []), on(others, 'All recordings in this event')]
  }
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
  const undo = () => { if (last) void saving.current.then(() => run(async () => {
    setUndos((all) => all.slice(0, -1))
    setNotice(null)
    if (last.does === 'edited') { await ask('POST', `projects/${project}/plan/edit`, last.back); setTried(null) }
    else if (last.does === 'added') { await erase(last.id); if (flag === last.id) setFlag(null) }
    else { const { does, ...body } = last; if (does === 'deleted') setFlag((await add(body)).marker.id); else await ask('PATCH', `markers/${last.id}`, { ...body, project }) }
  })) }

  const choose = (r: Recording) => { if (r !== rec) { setChosen(r.id); setFlag(null); setNow(0); setTried(null); setSize(null) } }
  const keys = useRef<(e: KeyboardEvent) => void>(() => {})
  keys.current = (e) => {
    const on = e.target as HTMLElement, k = e.key.toLowerCase(), v = video.current
    if (e.defaultPrevented || on.matches('input:not([type=range]), textarea, select') || document.querySelector('.menu') || [...document.querySelectorAll('dialog[open]')].at(-1) !== root.current?.closest('dialog')) return
    const does = (f: () => void) => { e.preventDefault(); f() }
    if ((here.mac ? e.metaKey : e.ctrlKey) && k === 'z' && !e.shiftKey) { if (last) does(undo); return }
    if ((here.mac ? e.metaKey : e.ctrlKey) && !e.shiftKey && !e.altKey && plan && rec && !getSelection()?.toString()) {
      if (k === 'c' && edited(its)) { does(() => copyFrom(rec)); return }
      if (k === 'v' && copy) { does(() => pasteOn(rec)); return }
    }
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

  if (q.error) return <div className="recordings-empty"><EmptyState icon="warning" title="Couldn't read the recordings" action={<Button onClick={() => refresh()}>Try again</Button>}>{q.error.message}</EmptyState></div>
  return <section ref={root} className="recordings">
    <Panel className="recordings-list"><Select label="Show" value={filter} data-testid="recordingsFilter" onChange={setFilter} options={[{ value: 'all', label: 'All' }, { value: 'used', label: project ? 'Used in this film' : 'Used in a film' }, { value: 'unused', label: 'Never used' }, { value: 'marked', label: 'With markers' }]} />
      <p className="note quiet">{plural(shown.length, 'recording')} · {plural(all.reduce((n, r) => n + r.markers.length, 0), 'marker')}</p>
      <div ref={list} className="side-scroll grow" role="listbox" aria-label="Recordings" data-testid="recordingsList">{shown.map((r) => <ListRow key={r.id} selected={r === rec} data-testid={`recording-${r.id}`} onClick={() => choose(r)}
        onContextMenu={(e) => { choose(r); if (plan) menuAt(e, r.id, [{ label: `Copy edits (${here.key('C')})`, disabled: !edited(editsOf(r)), onSelect: () => copyFrom(r) }, { label: `Paste edits (${here.key('V')})`, disabled: !copy || !inFilm(r), onSelect: () => pasteOn(r) }, ...(edited(editsOf(r)) ? [null, { heading: 'Use its edits for' }, ...useFor(r)] : [])]) }}>
        <span className="grow recording-words"><span className="row nowrap"><span className="type-control-label">{r.id}</span>{!!r.markers.length && <span className="row nowrap accent-text" style={{ gap: 4 }}><Icon name="flag" size={16} />{r.markers.length}<span className="visually-hidden"> marked</span></span>}{edited(editsOf(r)) && <span className="row nowrap quiet" title="Its color or framing is changed" data-testid={`edited-${r.id}`}><Icon name="contrast" size={16} /><span className="visually-hidden">edited</span></span>}<span className="grow" /><span className="quiet">{timecode(r.duration)}</span></span>
          <span className="note quiet clip-text">{[r.camera, r.created && wallClock(r.created)].filter(Boolean).join(' · ')}</span><UseLine length={Math.max(r.duration, 0.1)} parts={r.segments.filter((s) => s.state === 'used')} /></span></ListRow>)}</div></Panel>
    <div className="recordings-film">{trouble ? <Notice kind="error" actions={<Button size="sm" onClick={() => setTrouble(null)}>OK</Button>}>{trouble}</Notice> : notice && <Notice kind="success" data-testid="recordingsNotice">{notice}</Notice>}
      {rec ? <><Video key={rec.id} ref={video} path={rec.proxy} start={rec.id === target.take ? target.time : 0} scrub={false} fill shown={drawn} onSize={(w, h) => setSize([w, h])} onTime={setNow} />
        <div className="row nowrap"><IconButton icon="play" label="Play or pause (Space)" onClick={() => video.current?.toggle()} /><span className="time"><span data-testid="sourcePlayhead">{timecode(now)}</span><span className="quiet"> of {timecode(rec.duration)}</span></span><span className="grow" />
          <span className="note quiet">J K L play · ← → one frame · M marks</span><IconButton icon="undo" label={last ? UNDO[last.does] : 'Nothing to undo'} disabled={!last} data-testid="undoMarker" onClick={undo} /></div>
        <RecordingLane length={Math.max(rec.duration, 0.1)} now={now} selected={flag} data-testid="recordingTrack" parts={rec.segments.map((s) => ({ id: s.id, start: s.start, end: s.end, look: s.state, best: s.best, label: s.chapter ? chapterTitle(s.chapter) : undefined, title: stateWords(s) }))}
          flags={rec.markers.flatMap((m) => m.take_in === null || m.take_out === null ? [] : [{ id: m.id, start: m.take_in, end: m.take_out, label: `Marker ${markerLabel(m)} at ${timecode(m.take_in)}` }])}
          onSeek={(t) => video.current?.seek(t)} onSelect={setFlag} onMove={(id, edge, t) => { const m = rec.markers.find((x) => x.id === id); if (m) void update(m, edge === 'start' ? { t_in: t } : { t_out: t }) }} />
        <div className="row note quiet legend"><span><i className="part-used" />In the film</span><span><i className="part-unused" />Looked at, not used</span><span><i className="part-unusable" />Unusable</span><span><i className="legend-best" />The AI's best moment</span><span><Icon name="flag" size={16} />Your marker</span></div></>
        : q.isSuccess && <EmptyState icon="film" title="No recordings">Analyze this event to see its recordings here.</EmptyState>}</div>
    <Panel className="recordings-side"><div className="stack"><SegmentedControl label="What to do with this recording" value={tab} data-testid="recordingTab" options={[{ value: 'moment', label: 'Moment' }, { value: 'color', label: 'Color' }, { value: 'frame', label: 'Frame' }]} onChange={(t) => { setTried(null); tabNow.set(t) }} />
      {tab === 'moment' ? <><div className="tall"><Button variant="primary" wide icon="flag" disabled={!rec} data-testid="markMoment" title={`M · ${project ? 'Goes into this film now. Other films from this event will ask about it.' : 'Marked moments are always in films made from this event.'}`} onClick={mark}>Mark this moment</Button></div>
      {marker ? <MarkerPane key={marker.id} marker={marker} update={update} remove={remove} /> : here_ && <SegmentPane segment={here_} />}</>
        : !rec ? null : !plan || !inFilm(rec) ? <NoFilm target={target} take={rec.id} now={now} /> : <div key={rec.id} className="stack grow">
          {tab === 'color' ? <ColorControls saved={its.color ?? {}} picture={{ path: rec.proxy, at: lookAt(rec) }} busy={false} autoTitle="SimpleCut works out light and color for the whole recording" onTry={(does) => setTried(does && { take: rec.id, does })}
            onSave={({ look, ...values }) => { const { auto: _, ...was } = its.color ?? {}; return give([rec], { color: { ...was, ...values, look: look === undefined ? was.look : look } }) }} onAuto={(on) => void give([rec], on ? { auto: true } : { color: its.color?.look ? { look: its.color.look } : {} })} onReset={() => void give([rec], { color: {} })} lut={<CameraLut event={target.event} camera={rec.camera} />} />
            : <FrameControls saved={mine ?? {}} auto={aspect === 'wide' ? undefined : !mine} fill={size && zoomToFill(...size, aspect)} busy={false} onTry={(v) => setTried({ take: rec.id, does: { view: v } })} onSave={(values) => give([rec], { frame: values })} />}
          <span className="grow" /><div className="stack edit-foot"><p className="note quiet" data-testid="recordingScope">{scope(plan, inFilm(rec)!)}{tab === 'frame' && ' Speed and shake are set clip by clip, in Cut.'}</p>
          <div className="row nowrap edit-both"><Button title={`${here.key('C')} · its color and framing`} disabled={!edited(its)} data-testid="copyEdits" onClick={() => copyFrom(rec)}>Copy edits</Button><Button title={here.key('V')} disabled={!copy} data-testid="pasteEdits" onClick={() => pasteOn(rec)}>Paste edits</Button></div>
          <Button wide disabled={!edited(its)} data-testid="useEditsFor" {...menuButton('Use these edits for', useFor(rec))}>Use these edits for…</Button></div></div>}</div></Panel>
  </section>
}

/** A moment that shows what the recording looks like: the AI's best one, or its middle. */
const lookAt = (r: Recording) => { const best = r.segments.filter((s) => s.best).sort((a, b) => (b.brief_fit ?? 0) - (a.brief_fit ?? 0))[0]?.best; return best ? (best[0] + best[1]) / 2 : r.duration / 2 }

function scope(plan: Plan, take: string): string {
  const n = plan.chapters.flatMap((c) => c.slots).filter((s) => s.take === take).length
  return n ? `Changes ${n === 1 ? 'the clip' : `all ${n} clips`} this film uses from it, and any you add later.` : 'This film uses nothing from it yet. Clips you add get this.'
}

/** Color and framing belong to a film, so without one there's a choice to make first. */
function NoFilm({ target, take, now }: { target: RecordingsTarget; take: string; now: number }) {
  const films = useProjects().filter((p: Project) => p.events.includes(target.event) && p.has_plan)
  if (target.project || !films.length) return <p className="muted" data-testid="noFilm">{target.project ? 'Make the cut first. Then you can change how each recording looks in this film.' : 'Color and framing are set for a film. Make a film from this event first.'}</p>
  return <div className="stack" data-testid="noFilm"><p className="muted">Color and framing are set for a film. Which one?</p>{films.map((p) => <Button key={p.id} wide icon="film" onClick={() => openRecordings({ ...target, project: p.id, take, time: now })}><span className="clip-text">{p.title}</span></Button>)}</div>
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
