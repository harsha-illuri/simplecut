import { useQuery } from '@tanstack/react-query'
import { type DragEvent, type KeyboardEvent, useCallback, useEffect, useRef, useState } from 'react'
import { Button, Checkbox, IconButton, Picture, ProgressRing, SegmentedControl, Sheet, TextField } from '../components'
import type { EventKind, FootageEvent, Place, VideoFile } from '../../shared/types'
import { act, ask, frame, refresh, say } from '../app/api'
import { adding, copyFootage, go } from '../app/state'
import { Video, type VideoControl } from '../app/Video'
import { NewLuts, useNewLuts } from './Luts'
import { bytes, here, KINDS, plural, timecode } from '../app/words'

/** The videos being added to an event: what was dropped or chosen, which are in, and the one that's showing. */
interface Selection {
  videos: VideoFile[]; chosen: VideoFile[]; size: number; reading: boolean; nothing: boolean; current: string | null; where: Place | null; wontFit: boolean
  add: (paths: string[]) => Promise<void>; isIn: (v: VideoFile) => boolean; toggle: (path: string) => void; all: (on: boolean) => void; show: (path: string) => void
}

function useSelection(first: string[]): Selection {
  const [videos, setVideos] = useState<VideoFile[]>([]), [left, setLeft] = useState<ReadonlySet<string>>(new Set())  // left out by hand; everything else goes in
  const [reading, setReading] = useState(false), [nothing, setNothing] = useState(false), [current, show] = useState<string | null>(null), [where, setWhere] = useState<Place | null>(null)
  const have = useRef<VideoFile[]>([])
  const add = useCallback(async (paths: string[]) => {
    if (!paths.length) return
    setReading(true)
    const found = await window.desktop.findVideos(paths)  // a card can hold thousands of files
    have.current = [...have.current, ...found.filter((f) => !have.current.some((v) => v.path === f.path))]
    const all = have.current
    setVideos(all)
    setNothing(!all.length)
    show((now) => now ?? all[0]?.path ?? null)
    setWhere(await window.desktop.placeOf(all.map((v) => v.path)))
    setReading(false)
  }, [])
  const start = useRef(false)
  useEffect(() => { if (!start.current) { start.current = true; void add(first) } }, [add, first])
  const chosen = videos.filter((v) => !left.has(v.path)), size = chosen.reduce((n, v) => n + v.bytes, 0)
  return {
    videos, chosen, size, reading, nothing, current, where, add, show,
    wontFit: !!where && !where.sameDisk && size + 5e9 > where.free,  // the engine keeps the same 5 GB spare
    isIn: (v) => !left.has(v.path), all: (on) => setLeft(new Set(on ? [] : videos.map((v) => v.path))),
    toggle: (path) => setLeft((now) => { const next = new Set(now); if (!next.delete(path)) next.add(path); return next }),
  }
}

/** True from when it first comes into view. */
function useSeen<T extends Element>() {
  const ref = useRef<T>(null), [seen, setSeen] = useState(false)
  useEffect(() => {
    const watch = new IntersectionObserver(([e]) => { if (e?.isIntersecting) { setSeen(true); watch.disconnect() } }, { rootMargin: '200px' })
    watch.observe(ref.current!)
    return () => watch.disconnect()
  }, [])
  return [ref, seen] as const
}

function ClipRow({ video: v, selection: s, play }: { video: VideoFile; selection: Selection; play: () => void }) {
  const [ref, seen] = useSeen<HTMLDivElement>()
  const { data: length } = useQuery({ queryKey: ['length', v.path], queryFn: () => window.desktop.lengthOf(v.path), enabled: seen })
  const current = s.current === v.path
  useEffect(() => { if (current) ref.current?.scrollIntoView({ block: 'nearest' }) }, [current, ref])
  return <div ref={ref} className={`clip-row${current ? ' clip-row-current' : ''}${s.isIn(v) ? '' : ' clip-row-out'}`} data-testid={`clip-${v.name}`} onClick={() => s.show(v.path)} onDoubleClick={play}>
    <Checkbox label={`Add ${v.name}`} hideLabel checked={s.isIn(v)} onChange={() => s.toggle(v.path)} data-testid={`include-${v.name}`} />
    <span className="thumb">{seen && <Picture src={frame(v.path, Math.min(1, (length ?? 2) / 2), 160)} />}</span>
    <span className="grow"><span className="clip-text block">{v.name}</span><span className="note quiet clip-text block">{[length ? timecode(length) : null, bytes(v.bytes), v.folder].filter(Boolean).join(' · ')}</span></span>
  </div>
}

/** Drop folders or videos, play them, and keep only the ones you want: a list of clips beside a player. */
function FootagePicker({ selection: s, onFiles = async (f) => f }: { selection: Selection; /** Takes the files that aren't videos. */ onFiles?: (paths: string[]) => Promise<string[]> }) {
  const video = useRef<VideoControl>(null), [over, setOver] = useState(false)
  const drag = {
    onDragOver: (e: DragEvent) => { e.preventDefault(); e.stopPropagation(); setOver(true) }, onDragLeave: () => setOver(false),
    onDrop: (e: DragEvent) => { e.preventDefault(); e.stopPropagation(); setOver(false); void onFiles([...e.dataTransfer.files].map(window.desktop.pathOf).filter(Boolean)).then(s.add) },
  }
  const choose = async () => s.add(await window.desktop.chooseVideos())
  if (!s.videos.length) return <div className={`drop${over ? ' drop-over' : ''}`} data-testid="footageDropZone" {...drag}>
    {s.reading ? <ProgressRing label="Looking for videos" value={30} size={28} /> : <>
      <div className="row"><span className="muted">Drop a folder or videos here, or</span><Button size="sm" icon="folder" data-testid="chooseFootage" onClick={choose}>choose in {here.files}</Button></div>
      <p className={`note ${s.nothing ? 'accent-text' : 'quiet'}`}>{s.nothing ? 'No videos in there. SimpleCut reads MP4, MOV, M4V, MTS and MKV.' : 'You can play each one and pick which to add.'}</p></>}
  </div>
  const keys = (e: KeyboardEvent) => {
    const i = s.videos.findIndex((v) => v.path === s.current), to = { ArrowUp: -1, ArrowDown: 1 }[e.key]
    if (to) s.show(s.videos[Math.min(Math.max(0, i + to), s.videos.length - 1)]!.path)
    else if (e.key === ' ' && e.target === e.currentTarget) video.current?.toggle()
    else if (e.key.toLowerCase() === 'x' && s.current) s.toggle(s.current)
    else return
    e.preventDefault()
  }
  const now = s.videos.find((v) => v.path === s.current)
  return <div className="picker" data-testid="footageDropZone" {...drag}>
    <div className={`picker-list dense${over ? ' drop-over' : ''}`}>
      <div className="row picker-head"><span className="grow note"><span className="time" data-testid="footageCount">{s.chosen.length} of {s.videos.length} selected</span> <span className="quiet">{bytes(s.size)}</span></span>
        {s.reading && <ProgressRing label="Looking for videos" value={30} size={16} />}
        <Button disabled={s.chosen.length === s.videos.length} data-testid="selectAll" onClick={() => s.all(true)}>All</Button><Button disabled={!s.chosen.length} data-testid="selectNone" onClick={() => s.all(false)}>None</Button>
        <IconButton icon="plus" label="Add more folders or videos (or drop them here)" onClick={choose} /></div>
      <div className="picker-rows" tabIndex={0} role="group" aria-label="Videos found" onKeyDown={keys}>{s.videos.map((v) => <ClipRow key={v.path} video={v} selection={s} play={() => video.current?.play()} />)}</div>
    </div>
    <div className="stack picker-player" style={{ gap: 'var(--space-2)' }}><Video ref={video} path={s.current} />
      {now && <p className="type-control-label clip-text" title={now.path} data-testid="playingClip">{now.name}</p>}
      <p className="note quiet">Space plays · ↑ ↓ next clip · X adds or leaves out</p></div>
  </div>
}

/** Use the files where they are, or copy them into the library. Remembers the last answer. */
function PlacePicker({ selection: s }: { selection: Selection }) {
  const copy = copyFootage.use(), p = s.videos.length ? s.where : null
  const still = "Videos stay where they are. Don't move them: films need them."
  const note = !p ? copy ? "Videos are copied into the library; the originals aren't touched." : still
    : !copy ? p.drive ? `These are on “${p.drive}”. Keep it connected, or copy them.` : still
      : s.wontFit ? `Not enough space: ${bytes(s.size)} to copy, ${bytes(p.free)} free.` : p.sameDisk ? 'Copied on the same disk, so it takes no extra space.'
        : `Copies ${bytes(s.size)}. ${p.drive ? `You can remove “${p.drive}” once that's done.` : "The originals aren't touched."}`
  const tight = !!p && (copy ? s.wontFit : !!p.drive)
  return <div className="field grow"><span className="label">Original files</span>
    <SegmentedControl label="Original files" value={copy ? 'copy' : 'place'} options={[{ value: 'place', label: 'Use in place' }, { value: 'copy', label: 'Copy to library' }]} data-testid="footagePlace" onChange={(v) => copyFootage.set(v === 'copy')} />
    <p className={`note ${tight ? 'accent-text' : 'quiet'}`} data-testid="footagePlaceNote">{note}</p></div>
}

/** Add videos and do what comes after, while the app carries on; the event says so meanwhile. */
async function addVideos(event: FootageEvent, paths: string[], copy_in: boolean, then?: () => Promise<unknown>): Promise<void> {
  const count = (by: number) => adding.set(({ [event.id]: n = 0, ...rest }) => n + by ? { ...rest, [event.id]: n + by } : rest)
  count(paths.length)
  try {
    await ask('POST', `events/${event.id}/sources`, { paths, copy_in })
    await then?.()
  } catch (e) { say(`“${event.name}”: ${(e as Error).message}`) }
  await refresh((p) => p === 'events').catch(() => {})
  count(-paths.length)
  void refresh()
}

/** A name, a kind, the videos to add, where they live, and when to analyze. */
export function NewEventSheet({ dropped, onClose }: { dropped: string[]; onClose: () => void }) {
  const s = useSelection(dropped), copy = copyFootage.use(), luts = useNewLuts(s.chosen.map((v) => v.path))
  const [name, setName] = useState(''), [kind, setKind] = useState<EventKind>('trip'), [when, setWhen] = useState<'now' | 'tonight' | 'later'>('now'), [busy, setBusy] = useState(false)
  // tests can't drag from the Finder
  useEffect(() => { if (!dropped.length) void window.desktop.testFootage().then(s.add) }, [dropped.length, s.add])
  const ok = !!name.trim() && !busy && !s.reading && !(copy && s.wontFit)
  const make = async () => {
    if (!ok) return
    setBusy(true)
    const made = await act<FootageEvent>('POST', 'events', { name: name.trim(), kind }, (p) => p === 'events')
    if (!made) { setBusy(false); return }  // the words and the choices stay for another try
    const path = `events/${made.data.id}`
    if (s.chosen.length) void addVideos(made.data, s.chosen.map((v) => v.path), copy, async () => {
      if (Object.values(luts.chosen).some(Boolean)) await ask('PUT', `${path}/luts`, { cameras: luts.chosen })
      if (when !== 'later') await ask('POST', `${path}/analyze`, { when })
    })
    go({ section: 'events', event: null })
    onClose()
  }
  return <Sheet open title="New event" width={920} onClose={onClose} onSubmit={make} actions={<>
    {!name.trim() && !!s.chosen.length && <span className="note quiet" style={{ alignSelf: 'center' }}>Give the event a name</span>}
    <Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!ok} data-testid="createEvent" onClick={make}>{busy ? 'Creating…' : 'Create event'}</Button></>}>
    <div className="columns"><div className="grow"><TextField label="Name" value={name} onChange={setName} placeholder="Lake Tahoe, Jul 2026" autoFocus data-testid="eventName" /></div>
      <div className="field"><span className="label">Kind</span><SegmentedControl label="Kind" value={kind} options={KINDS} onChange={setKind} data-testid="eventKind" /></div></div>
    <FootagePicker selection={s} onFiles={luts.drop} /><NewLuts luts={luts} />
    <div className="columns"><PlacePicker selection={s} />
      <div className="field grow"><span className="label">Analyze</span><SegmentedControl label="Analyze" value={when} options={[{ value: 'now', label: 'Now' }, { value: 'tonight', label: 'Tonight' }, { value: 'later', label: 'Later' }]} data-testid="eventWhen" onChange={setWhen} />
        <p className="note quiet">{when === 'now' ? 'Starts right away, in the background. On a fast computer, an hour of footage takes about half an hour. A slower one can take several times as long.' : when === 'tonight' ? `Ready by morning, if SimpleCut stays open and this ${here.computer} stays awake.` : 'Start it from the event.'}</p></div></div>
  </Sheet>
}

const NONE: string[] = []
/** Add videos to an event that exists: the same picker, with where the files live. */
export function AddFootageSheet({ event, dropped = NONE, onClose }: { event: FootageEvent; dropped?: string[]; onClose: () => void }) {
  const s = useSelection(dropped), copy = copyFootage.use()
  const add = () => { void addVideos(event, s.chosen.map((v) => v.path), copy); onClose() }
  return <Sheet open title={`Add videos to “${event.name}”`} width={920} onClose={onClose} actions={<><Button onClick={onClose}>Cancel</Button>
    <Button variant="primary" disabled={!s.chosen.length || s.reading || copy && s.wontFit} data-testid="addVideos" onClick={add}>{s.chosen.length ? `Add ${plural(s.chosen.length, 'video')}` : 'Add'}</Button></>}>
    <FootagePicker selection={s} /><PlacePicker selection={s} />
  </Sheet>
}
